#!/usr/bin/env python3
"""
Prepare .hack MWo3 code overlays (DATA/*.PRG) for PS2Recomp.

The IMOQ games load several code overlays into the same EE address range
(INFECTION: 0x00400800). Each overlay file is a 0x40-byte MWo3 header followed
by the image that is copied verbatim to the load address, so a PRG can be
recompiled as if it were a tiny ELF linked at that address.

For every overlay this script writes:

  build/overlays/<name>.elf               analysis/recompilation ELF (game data,
                                          never committed)
  config/symbols/overlays/<NAME>.csv      Ghidra-style function map
  config/recomp/overlays/<NAME>.toml      ps2_recomp config (overlay mode)

The ELF carries one executable section per discovered code range and plain
data sections for everything else, so the recompiler never decodes data.

Function discovery (overlays have no symbol table):
  * linear sweep of the header-declared text range: a function ends at the
    first JR/J terminator (plus delay slot) that is not jumped over by an
    earlier forward branch; zero padding separates functions;
  * every JAL target inside the image starts a function (sweep functions are
    split at those addresses);
  * the overlay constructor list (header ctor_a..ctor_b) seeds code that
    lives outside the declared text range, followed recursively through JAL.

Usage:
  prepare_mwo3_overlays.py <game_dir> [--overlay DEMO ...]
"""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

HEADER_SIZE = 0x40
MAGIC = b"MWo3"


@dataclass
class Overlay:
    path: Path
    name: str            # upper-case file stem, e.g. DEMO
    kind: int
    load: int
    text_size: int
    data_size: int
    bss_size: int
    ctor_a: int
    ctor_b: int
    internal_name: str
    image: bytes         # whole file, mapped at `load`
    functions: dict[int, int] = field(default_factory=dict)  # start -> end
    notes: list[str] = field(default_factory=list)

    @property
    def end(self) -> int:
        return self.load + len(self.image)

    @property
    def text_start(self) -> int:
        return self.load + HEADER_SIZE

    @property
    def text_end(self) -> int:
        return min(self.text_start + self.text_size, self.end)

    def word(self, addr: int) -> int:
        off = addr - self.load
        if off < 0 or off + 4 > len(self.image):
            raise IndexError(hex(addr))
        return struct.unpack_from("<I", self.image, off)[0]

    def in_image(self, addr: int) -> bool:
        return self.load <= addr < self.end


def parse_overlay(path: Path) -> Overlay:
    data = path.read_bytes()
    if len(data) < HEADER_SIZE or data[:4] != MAGIC:
        raise ValueError(f"{path}: not an MWo3 overlay")
    kind, load, text_size, data_size, bss, ctor_a, ctor_b = struct.unpack_from("<7I", data, 4)
    internal = data[0x20:0x40].split(b"\0", 1)[0].decode("ascii", "replace")
    return Overlay(path, path.stem.upper(), kind, load, text_size, data_size, bss,
                   ctor_a, ctor_b, internal, data)


# ---------------------------------------------------------------- decoding

def sext16(v: int) -> int:
    return v - 0x10000 if v & 0x8000 else v


def branch_target(pc: int, w: int) -> int | None:
    """Conditional/relative branch target, or None."""
    op = w >> 26
    rs = (w >> 21) & 31
    rt = (w >> 16) & 31
    if op in (4, 5, 6, 7, 20, 21, 22, 23):
        pass
    elif op == 1 and rt in (0, 1, 2, 3, 16, 17, 18, 19):
        pass
    elif op in (16, 17, 18) and rs == 8:       # BCzF/BCzT (+likely)
        pass
    else:
        return None
    return (pc + 4 + (sext16(w & 0xFFFF) << 2)) & 0xFFFFFFFF


def is_unconditional_branch(w: int) -> bool:
    op = w >> 26
    rs = (w >> 21) & 31
    rt = (w >> 16) & 31
    if op == 4 and rs == 0 and rt == 0:          # b / beq zero,zero
        return True
    if op == 1 and rs == 0 and rt in (1, 17):    # bgez/bgezal zero
        return rt == 1
    return False


def j_target(pc: int, w: int) -> int:
    return ((pc + 4) & 0xF0000000) | ((w & 0x03FFFFFF) << 2)


def is_jr(w: int) -> bool:
    return (w >> 26) == 0 and (w & 0x3F) == 8


def is_jal(w: int) -> bool:
    return (w >> 26) == 3


def is_j(w: int) -> bool:
    return (w >> 26) == 2


def find_function_end(ov: Overlay, start: int, limit: int) -> int:
    """Return exclusive end address of the function starting at `start`."""
    pc = start
    furthest = start
    while pc + 4 <= limit:
        w = ov.word(pc)
        t = branch_target(pc, w)
        if t is not None and t > furthest and t < limit:
            furthest = t
        terminator = False
        if is_jr(w):
            terminator = True
        elif is_j(w):
            t2 = j_target(pc, w)
            if start <= t2 < limit and t2 > pc:
                furthest = max(furthest, t2)
            else:
                terminator = True
        elif is_unconditional_branch(w):
            t2 = branch_target(pc, w)
            if t2 is not None and t2 < pc:
                terminator = True
        if terminator and pc >= furthest:
            return min(pc + 8, limit)
        pc += 4
    return limit


def collect_jal_targets(ov: Overlay, start: int, end: int) -> set[int]:
    out = set()
    for pc in range(start, end, 4):
        w = ov.word(pc)
        if is_jal(w) or is_j(w):
            t = j_target(pc, w)
            if ov.in_image(t) and is_jal(w):
                out.add(t)
    return out


def discover(ov: Overlay) -> None:
    funcs: dict[int, int] = {}

    # 1. Linear sweep over the declared text range.
    pc = ov.text_start
    while pc < ov.text_end:
        if ov.word(pc) == 0:
            pc += 4
            continue
        end = find_function_end(ov, pc, ov.text_end)
        funcs[pc] = end
        pc = end

    # 2. Seeds outside the text range: constructor list.
    seeds: list[int] = []
    if ov.in_image(ov.ctor_a) and ov.ctor_a <= ov.ctor_b <= ov.end:
        for a in range(ov.ctor_a, ov.ctor_b, 4):
            t = ov.word(a)
            if ov.in_image(t) and (t & 3) == 0:
                seeds.append(t)
            elif t not in (0, 0xFFFFFFFF):
                ov.notes.append(f"ctor entry 0x{t:08x} at 0x{a:08x} outside image")

    # 3. JAL targets (inside and outside text) become function starts.
    def covering(addr: int) -> int | None:
        for s, e in funcs.items():
            if s <= addr < e:
                return s
        return None

    worklist = list(seeds)
    for s, e in list(funcs.items()):
        worklist.extend(collect_jal_targets(ov, s, e))

    seen = set()
    while worklist:
        t = worklist.pop()
        if t in seen or t in funcs:
            seen.add(t)
            continue
        seen.add(t)
        owner = covering(t)
        if owner is not None:
            # Split the covering function at the JAL target.
            funcs[t] = funcs[owner]
            funcs[owner] = t
            continue
        limit = ov.end
        nxt = [s for s in funcs if s > t]
        if nxt:
            limit = min(limit, min(nxt))
        if ov.ctor_a > t:
            limit = min(limit, ov.ctor_a)
        end = find_function_end(ov, t, limit)
        funcs[t] = end
        worklist.extend(collect_jal_targets(ov, t, end))

    ov.functions = dict(sorted(funcs.items()))

    # Diagnostics: data words that point into the middle of a function.
    starts = set(ov.functions)
    data_lo = ov.text_end
    for a in range(data_lo, ov.end - 3, 4):
        v = ov.word(a)
        if ov.text_start <= v < ov.text_end and (v & 3) == 0 and v not in starts:
            if covering(v) is not None:
                ov.notes.append(f"data pointer 0x{v:08x} at 0x{a:08x} lands inside a function")


# ---------------------------------------------------------------- ELF writer

def code_ranges(ov: Overlay) -> list[tuple[int, int]]:
    ranges: list[list[int]] = []
    for s, e in ov.functions.items():
        if ranges and s - ranges[-1][1] <= 0x10 and all(
                ov.word(a) == 0 for a in range(ranges[-1][1], s, 4)):
            ranges[-1][1] = max(ranges[-1][1], e)
        else:
            ranges.append([s, e])
    return [(a, b) for a, b in ranges]


def build_elf(ov: Overlay) -> bytes:
    # Sections covering the whole image, in address order.
    secs: list[tuple[str, int, int, int]] = []   # name, type, flags, addr, size -> encoded later
    layout: list[tuple[str, bool, int, int]] = []  # name, is_code, addr, end
    cursor = ov.load
    for i, (a, b) in enumerate(code_ranges(ov)):
        if a > cursor:
            layout.append((f".data.{len(layout)}", False, cursor, a))
        layout.append((f".text.{i}", True, a, b))
        cursor = b
    if cursor < ov.end:
        layout.append((f".data.{len(layout)}", False, cursor, ov.end))

    shstr = bytearray(b"\0")

    def name_off(n: str) -> int:
        off = len(shstr)
        shstr.extend(n.encode() + b"\0")
        return off

    ehsize, phentsize, shentsize = 52, 32, 40
    image_off = 0x1000
    image = ov.image
    bss_addr = ov.end
    memsz = len(image) + ov.bss_size

    sh_entries = [bytes(shentsize)]
    for name, is_code, a, b in layout:
        flags = 0x2 | (0x4 if is_code else 0x1)        # ALLOC | EXEC or WRITE
        sh_entries.append(struct.pack("<10I", name_off(name), 1, flags, a,
                                      image_off + (a - ov.load), b - a, 0, 0, 4, 0))
    if ov.bss_size:
        sh_entries.append(struct.pack("<10I", name_off(".bss"), 8, 0x3, bss_addr,
                                      image_off + len(image), ov.bss_size, 0, 0, 16, 0))
    shstr_name = name_off(".shstrtab")
    shstr_off = image_off + len(image)
    sh_entries.append(struct.pack("<10I", shstr_name, 3, 0, 0, shstr_off, 0, 0, 0, 1, 0))
    # patch shstrtab size after all names are added
    shstr_size = len(shstr)
    sh_entries[-1] = struct.pack("<10I", shstr_name, 3, 0, 0, shstr_off, shstr_size, 0, 0, 1, 0)

    shoff = (shstr_off + shstr_size + 3) & ~3
    shnum = len(sh_entries)

    e_ident = b"\x7fELF" + bytes([1, 1, 1, 0]) + bytes(8)
    ehdr = e_ident + struct.pack("<HHIIIIIHHHHHH",
                                 2, 8, 1,          # ET_EXEC, EM_MIPS, EV_CURRENT
                                 0,                # e_entry: none (not a boot image)
                                 ehsize, shoff, 0x20924001,
                                 ehsize, phentsize, 1, shentsize, shnum, shnum - 1)
    phdr = struct.pack("<8I", 1, image_off, ov.load, ov.load, len(image), memsz, 7, 0x10)

    out = bytearray(ehdr + phdr)
    out.extend(bytes(image_off - len(out)))
    out.extend(image)
    out.extend(shstr)
    out.extend(bytes(shoff - len(out)))
    for e in sh_entries:
        out.extend(e)
    return bytes(out)


# ---------------------------------------------------------------- outputs

def write_outputs(ov: Overlay, game_dir: Path) -> None:
    elf_path = REPO / "build" / "overlays" / f"{ov.name}.elf"
    csv_path = REPO / "config" / "symbols" / "overlays" / f"{ov.name}.csv"
    toml_path = REPO / "config" / "recomp" / "overlays" / f"{ov.name}.toml"
    for p in (elf_path, csv_path, toml_path):
        p.parent.mkdir(parents=True, exist_ok=True)

    elf_path.write_bytes(build_elf(ov))

    prefix = ov.name.lower()
    with csv_path.open("w") as f:
        f.write("Name,Start,End,Size\n")
        for s, e in ov.functions.items():
            f.write(f"{prefix}_sub_{s:08X},0x{s:08X},0x{e:08X},{e - s}\n")

    rel = lambda p: p.relative_to(REPO).as_posix()
    toml_path.write_text(
        f"""# Generated by tools/scripts/prepare_mwo3_overlays.py -- do not edit by hand.
#
# MWo3 overlay {ov.path.name} ("{ov.internal_name}")
# load=0x{ov.load:08X} text=0x{ov.text_size:X} data=0x{ov.data_size:X} bss=0x{ov.bss_size:X}
# ctors=0x{ov.ctor_a:08X}..0x{ov.ctor_b:08X}

[general]
input = "{rel(elf_path)}"
output = "generated/overlays/{ov.name}"
ghidra_output = "{rel(csv_path)}"
overlay_name = "{prefix}"
single_file_output = false
patch_syscalls = false
patch_cop0 = true
patch_cache = true
stubs = []
skip = []
""")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game_dir", type=Path, help="extracted disc root, e.g. game/infection")
    ap.add_argument("--overlay", action="append", help="only these overlay stems (default: all DATA/*.PRG)")
    args = ap.parse_args()

    prgs = sorted((args.game_dir / "DATA").glob("*.PRG"))
    if args.overlay:
        wanted = {o.upper() for o in args.overlay}
        prgs = [p for p in prgs if p.stem.upper() in wanted]
    if not prgs:
        print("no overlays found", file=sys.stderr)
        return 1

    for p in prgs:
        ov = parse_overlay(p)
        discover(ov)
        write_outputs(ov, args.game_dir)
        n_code = sum(e - s for s, e in ov.functions.items())
        print(f"{ov.name:8s} load=0x{ov.load:08X} size=0x{len(ov.image):X} "
              f"functions={len(ov.functions)} code=0x{n_code:X} ranges={len(code_ranges(ov))}")
        for n in ov.notes[:10]:
            print(f"    note: {n}")
        if len(ov.notes) > 10:
            print(f"    ... {len(ov.notes) - 10} more notes")
    return 0


if __name__ == "__main__":
    sys.exit(main())

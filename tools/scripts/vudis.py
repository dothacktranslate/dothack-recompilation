#!/usr/bin/env python3
"""Minimal PS2 VU microcode disassembler (VU0/VU1 micro mode).

Usage: vudis.py <code.bin> [start_hex] [end_hex]
"""
import struct
import sys

BC = "xyzw"


def dest(v):
    d = (v >> 21) & 0xF
    return "".join(c for c, bit in zip("xyzw", (8, 4, 2, 1)) if d & bit)


def upper(u):
    ft, fs, fd = (u >> 16) & 31, (u >> 11) & 31, (u >> 6) & 31
    op = u & 0x3F
    dt = dest(u)
    flags = "".join(n for n, b in (("[I]", 31), ("[E]", 30), ("[M]", 29), ("[D]", 28), ("[T]", 27)) if u >> b & 1)
    bc = BC[u & 3]
    if op < 0x3C:
        names_bc = {0: "add", 1: "sub", 2: "madd", 3: "msub", 4: "max", 5: "mini", 6: "mul"}
        if op < 0x1C:
            n = names_bc[op >> 2]
            return f"{n}{bc}.{dt} vf{fd}, vf{fs}, vf{ft}{bc} {flags}"
        tbl = {0x1C: "mulq", 0x1D: "maxi", 0x1E: "muli", 0x1F: "minii", 0x20: "addq", 0x21: "maddq",
               0x22: "addi", 0x23: "maddi", 0x24: "subq", 0x25: "msubq", 0x26: "subi", 0x27: "msubi",
               0x28: "add", 0x29: "madd", 0x2A: "mul", 0x2B: "max", 0x2C: "sub", 0x2D: "msub",
               0x2E: "opmsub", 0x2F: "mini"}
        n = tbl.get(op)
        if n is None:
            return f"?upper {u:08x}"
        if op >= 0x28:
            return f"{n}.{dt} vf{fd}, vf{fs}, vf{ft} {flags}"
        return f"{n}.{dt} vf{fd}, vf{fs} {flags}"
    sp = (u & 3) | ((u >> 4) & 0x7C)
    if sp < 0x10 or 0x18 <= sp < 0x1C:
        n = {0: "adda", 1: "suba", 2: "madda", 3: "msuba", 6: "mula"}[sp >> 2]
        return f"{n}{bc}.{dt} ACC, vf{fs}, vf{ft}{bc} {flags}"
    if 0x10 <= sp < 0x14:
        return f"itof{(0, 4, 12, 15)[sp & 3]}.{dt} vf{ft}, vf{fs} {flags}"
    if 0x14 <= sp < 0x18:
        return f"ftoi{(0, 4, 12, 15)[sp & 3]}.{dt} vf{ft}, vf{fs} {flags}"
    tbl = {0x1C: "mulaq", 0x1D: "abs", 0x1E: "mulai", 0x1F: "clip", 0x20: "addaq", 0x21: "maddaq",
           0x22: "addai", 0x23: "maddai", 0x24: "subaq", 0x25: "msubaq", 0x26: "subai", 0x27: "msubai",
           0x28: "adda", 0x29: "madda", 0x2A: "mula", 0x2C: "suba", 0x2D: "msuba", 0x2E: "opmula",
           0x2F: "nop"}
    n = tbl.get(sp)
    if n is None:
        return f"?uspecial {u:08x}"
    if n == "nop":
        return f"nop {flags}".strip()
    if n == "abs":
        return f"abs.{dt} vf{ft}, vf{fs} {flags}"
    if n == "clip":
        return f"clipw.xyz vf{fs}, vf{ft}w {flags}"
    return f"{n}.{dt} ACC, vf{fs}, vf{ft} {flags}"


def simm(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


def lower(lw, pc):
    it, is_, id_ = (lw >> 16) & 31, (lw >> 11) & 31, (lw >> 6) & 31
    ft, fs = it, is_
    dt = dest(lw)
    if lw >> 31:
        op = lw & 0x3F
        if op < 0x3C:
            t = {0x30: f"iadd vi{id_}, vi{is_}, vi{it}", 0x31: f"isub vi{id_}, vi{is_}, vi{it}",
                 0x32: f"iaddi vi{it}, vi{is_}, {simm(id_, 5)}", 0x34: f"iand vi{id_}, vi{is_}, vi{it}",
                 0x35: f"ior vi{id_}, vi{is_}, vi{it}"}
            return t.get(op, f"?lower {lw:08x}")
        sp = (lw & 3) | ((lw >> 4) & 0x7C)
        fsf = "xyzw"[(lw >> 21) & 3]
        ftf = "xyzw"[(lw >> 23) & 3]
        t = {0x30: f"move.{dt} vf{ft}, vf{fs}", 0x31: f"mr32.{dt} vf{ft}, vf{fs}",
             0x34: f"lqi.{dt} vf{ft}, (vi{is_}++)", 0x35: f"sqi.{dt} vf{fs}, (vi{it}++)",
             0x36: f"lqd.{dt} vf{ft}, (--vi{is_})", 0x37: f"sqd.{dt} vf{fs}, (--vi{it})",
             0x38: f"div Q, vf{fs}{fsf}, vf{ft}{ftf}", 0x39: f"sqrt Q, vf{ft}{ftf}",
             0x3A: f"rsqrt Q, vf{fs}{fsf}, vf{ft}{ftf}", 0x3B: "waitq",
             0x3C: f"mtir vi{it}, vf{fs}{fsf}", 0x3D: f"mfir.{dt} vf{ft}, vi{is_}",
             0x3E: f"ilwr.{dt} vi{it}, (vi{is_})", 0x3F: f"iswr.{dt} vi{it}, (vi{is_})",
             0x40: f"rnext.{dt} vf{ft}, R", 0x41: f"rget.{dt} vf{ft}, R", 0x42: f"rinit R, vf{fs}{fsf}",
             0x43: f"rxor R, vf{fs}{fsf}", 0x64: f"mfp.{dt} vf{ft}, P", 0x68: f"xtop vi{it}",
             0x69: f"xitop vi{it}", 0x6C: f"xgkick vi{is_}", 0x70: f"esadd P, vf{fs}",
             0x71: f"ersadd P, vf{fs}", 0x72: f"eleng P, vf{fs}", 0x73: f"erleng P, vf{fs}",
             0x74: f"eatanxy P, vf{fs}", 0x75: f"eatanxz P, vf{fs}", 0x76: f"esum P, vf{fs}",
             0x78: f"esqrt P, vf{fs}{fsf}", 0x79: f"ersqrt P, vf{fs}{fsf}", 0x7A: f"ercpr P, vf{fs}{fsf}",
             0x7B: "waitp", 0x7C: f"esin P, vf{fs}{fsf}", 0x7D: f"eatan P, vf{fs}{fsf}",
             0x7E: f"eexp P, vf{fs}{fsf}"}
        if lw == 0x8000033C:
            return "nop"
        return t.get(sp, f"?lspecial {lw:08x}")
    hi = (lw >> 25) & 0x7F
    i11 = simm(lw, 11)
    tgt = (pc + 8 + i11 * 8) & 0x3FFF
    i15 = ((lw >> 10) & 0x7800) | (lw & 0x7FF)
    t = {0x00: f"lq.{dt} vf{ft}, {i11}(vi{is_})", 0x01: f"sq.{dt} vf{fs}, {i11}(vi{it})",
         0x04: f"ilw.{dt} vi{it}, {i11}(vi{is_})", 0x05: f"isw.{dt} vi{it}, {i11}(vi{is_})",
         0x08: f"iaddiu vi{it}, vi{is_}, {i15}", 0x09: f"isubiu vi{it}, vi{is_}, {i15}",
         0x10: f"fceq vi1, 0x{lw & 0xFFFFFF:x}", 0x11: f"fcset 0x{lw & 0xFFFFFF:x}",
         0x12: f"fcand vi1, 0x{lw & 0xFFFFFF:x}", 0x13: f"fcor vi1, 0x{lw & 0xFFFFFF:x}",
         0x14: f"fseq vi{it}, 0x{((lw >> 10) & 0x800) | (lw & 0x7FF):x}",
         0x15: f"fsset 0x{((lw >> 10) & 0x800) | (lw & 0x7FF):x}",
         0x16: f"fsand vi{it}, 0x{((lw >> 10) & 0x800) | (lw & 0x7FF):x}",
         0x17: f"fsor vi{it}, 0x{((lw >> 10) & 0x800) | (lw & 0x7FF):x}",
         0x18: f"fmeq vi{it}, vi{is_}", 0x1A: f"fmand vi{it}, vi{is_}", 0x1B: f"fmor vi{it}, vi{is_}",
         0x1C: f"fcget vi{it}", 0x20: f"b 0x{tgt:x}", 0x21: f"bal vi{it}, 0x{tgt:x}",
         0x24: f"jr vi{is_}", 0x25: f"jalr vi{it}, vi{is_}",
         0x28: f"ibeq vi{it}, vi{is_}, 0x{tgt:x}", 0x29: f"ibne vi{it}, vi{is_}, 0x{tgt:x}",
         0x2C: f"ibltz vi{is_}, 0x{tgt:x}", 0x2D: f"ibgtz vi{is_}, 0x{tgt:x}",
         0x2E: f"iblez vi{is_}, 0x{tgt:x}", 0x2F: f"ibgez vi{is_}, 0x{tgt:x}"}
    return t.get(hi, f"?lower {lw:08x}")


def main():
    data = open(sys.argv[1], "rb").read()
    start = int(sys.argv[2], 16) if len(sys.argv) > 2 else 0
    end = int(sys.argv[3], 16) if len(sys.argv) > 3 else len(data)
    for pc in range(start, end, 8):
        lw, uw = struct.unpack_from("<II", data, pc)
        if uw >> 31:
            lo = f"loi {struct.unpack('<f', struct.pack('<I', lw))[0]!r} (0x{lw:08x})"
        else:
            lo = lower(lw, pc)
        print(f"{pc:04x}: {upper(uw):40s} | {lo}")


if __name__ == "__main__":
    main()

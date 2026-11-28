# Overnight progress — 2026-11-27/28

All work is committed locally on branch `overlay-support` in both this repo and
`extern/PS2Recomp`. Nothing has been pushed.

## Where INFECTION gets to now

1. Boot, IOP modules, sound data load.
2. DEMO.PRG overlay loads and runs (recompiled).
3. Bandai movie logo, then the in-engine CyberConnect2 and ".hack" project
   logos and the "You have new mail" Mailer intro render correctly.
4. LOGO_B/C/H and the full OPENING.PSS movie play (video + audio).
5. After the opening the screen is white for ~40 s (threads healthy and
   frame-locked), then the attract loop restarts OPENING.PSS — which plays
   **black** the second time. Start/Cross presses during the white phase have
   no visible effect, and TOPPAGE.PRG is never loaded.

Before tonight the build stopped at the first jump into DEMO.PRG.

## Fixes made (in order found)

| Problem | Cause | Fix |
|---|---|---|
| Crash at `0x40f600` (DEMO.PRG ctor) | MWo3 overlays (`DATA/*.PRG`, all at `0x400800`) were never recompiled | Overlay mode in ps2_recomp + runtime overlay registry; `tools/scripts/prepare_mwo3_overlays.py` |
| Logo froze ~60 s after 1st frame | `sceGsSyncV` stub blocked; the idle thread then piled up `WakeupThread(main)` requests that starved DEMO's movie thread | VSync wait modelled as a busy wait (only higher-priority threads may run) |
| Garbage tiles after opening, loaders never ran | `ccPcmSound` creates a semaphore with `max_count = 0`; runtime rejected it → `WaitSema(-1)` spin | Accept `max_count <= 0` as unbounded |
| 3D scene thread hogged the CPU | Recompiler emitted `bc2t` as "VU0 Z flag set" instead of "VU0 busy" | `bc2t/bc2f` now test VPU-STAT.VBS0 |
| (hardware accuracy) | VIF DMA chains sent tag vifcodes even with CHCR.TTE clear | Only when TTE is set (no effect on INFECTION, whose chains set TTE) |
| Logos/Mailer missing, GS registers full of garbage | VIF1 PATH2 only looked at the *first* GIF tag for an IMAGE continuation; texture pixels in the next 64 KB DIRECTHL were parsed as GIF commands | Walk all tags in the DIRECT payload |

## New developer tooling (all opt-in env vars)

| Variable | Effect |
|---|---|
| `PS2X_SCREENSHOT_DIR=dir` / `PS2X_SCREENSHOT_INTERVAL=s` | Save the window as PNG every *s* seconds |
| `PS2X_PAD_SCRIPT="105:start:0.5,119:cross"` | Scripted pad presses at wall-clock seconds |
| `PS2X_TRACE_THREADS=1` | Guest thread table (status, prio, wait, pc, wakeups) every 2 s |
| `PS2X_TRACE_PAD=1` | Log pad button changes |
| `PS2X_GS_DUMP_AT=125,135` | Write GS register + draw-history dumps to `ps2_debug_dumps/` |
| `PS2X_TRACE_GIF=1` | Report misparsed GIF tags, filler packets, and the VIF DMA tags that sent them |
| `PS2X_DEBUG_UI=1` | Open the ImGui debugger at launch (now hidden by default; F1 toggles) |
| CMake `-DDOTHACK_ENABLE_LTO=ON` | Re-enable LTO (now off: links take ~1 min instead of ~15) |

## Open issues / best leads

1. **White screen after the opening: nothing is drawn — VU1 output is wrong.**
   A GS dump during it (`PS2X_GS_DUMP_AT=168`) shows clean texture uploads
   and context setup but zero completed draws. VU1 *is* XGKICKing (~3k PATH1
   packets per 16k submits). A sample packet decodes as a correct GIF tag
   (PACKED, NLOOP 4, regs FOG/ST/RGBAQ/XYZ2, PRIM = TME+IIP+FGE+ABE triangle
   strip), but every vertex has **X = Y = Z = 0 with ADC set** and garbage
   ST/Q. So the game's VU1 microcode runs and frames packets, but its
   transform results are wrong: either the VU1 interpreter mis-executes this
   microcode, or vertex/matrix input (VIF1 UNPACK into VU1 data memory) is
   wrong. `PS2X_TRACE_GIF=1` prints sample PATH1 packets (`[gif-path1]`) and
   per-path counts (`[gif-paths]`).
2. **Second OPENING.PSS playback is black** (movie threads run; first
   playback was fine). Likely playback state in the project's MPEG/IPU
   path isn't reset between movies.
3. **Start does nothing during the white phase.** May resolve once the
   real title renders; otherwise trace what DEMO.PRG polls.

## Suggested next steps

- Confirm the title's expected input edge (Start) once something renders.
- Consider upstreaming the generic fixes (overlay mode, BC2, semaphores) to
  PS2Recomp.

## Follow-up (2026-11-28): white screen root cause

The "VU1 output is wrong" lead turned out to be bad *input*: the 17-qword
matrix/light UNPACK the game sends to VU1 was all zeros. Traced back:

- `R5900Context` zeroed VF0 for every thread created by `StartThread` (only
  the main context re-set it). .hack's 3D scene thread therefore computed
  `sceVu0UnitMatrix` and every `* vf0w` product as zero, so all ccCoord
  local/world matrices and the camera matrix were zero. Fixed in the
  constructor.
- Recompiler `vsqi`/`vsqd` swapped their register fields (corrupting vi0 in
  `ccCoord::_SetLWMatrix`); VU0 macro loads/stores now hit VU0 data memory.
- All `sceVu0*` HLE stubs removed from `config/recomp/SLUS_202.67.toml`
  (the `sceVu0MulMatrix` stub had its operands reversed); libvu0 is now
  recompiled from the original code.
- Also: DMA chain tags honour the SPR address bit; VIF UNPACK V4-5 expands
  channels to 8 bits.

New tools: `PS2X_VU1_DUMP_DIR`, `PS2X_TRACE_UNPACK`, `PS2X_TRACE_VIFCODE`,
and `tools/scripts/vudis.py` (VU microcode disassembler).

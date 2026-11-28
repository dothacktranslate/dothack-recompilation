# Overnight progress — 2026-11-27/28

All work is committed locally on branch `overlay-support` in both this repo and
`extern/PS2Recomp`. Nothing has been pushed.

## Where INFECTION gets to now

1. Boot, IOP modules, sound data load.
2. DEMO.PRG overlay loads and runs (recompiled).
3. LOGO_B, LOGO_C, LOGO_H and the full OPENING.PSS movie play (video + audio).
4. After the opening the game enters its attract/title phase: the screen goes
   white for ~40 s (threads are healthy and frame-locked), then the attract
   loop restarts OPENING.PSS. Pressing Start/Cross (scripted) during the white
   phase has no visible effect yet, and TOPPAGE.PRG is never loaded.

Before tonight the build stopped at the first jump into DEMO.PRG.

## Fixes made (in order found)

| Problem | Cause | Fix |
|---|---|---|
| Crash at `0x40f600` (DEMO.PRG ctor) | MWo3 overlays (`DATA/*.PRG`, all at `0x400800`) were never recompiled | Overlay mode in ps2_recomp + runtime overlay registry; `tools/scripts/prepare_mwo3_overlays.py` |
| Logo froze ~60 s after 1st frame | `sceGsSyncV` stub blocked; the idle thread then piled up `WakeupThread(main)` requests that starved DEMO's movie thread | VSync wait modelled as a busy wait (only higher-priority threads may run) |
| Garbage tiles after opening, loaders never ran | `ccPcmSound` creates a semaphore with `max_count = 0`; runtime rejected it → `WaitSema(-1)` spin | Accept `max_count <= 0` as unbounded |
| 3D scene thread hogged the CPU | Recompiler emitted `bc2t` as "VU0 Z flag set" instead of "VU0 busy" | `bc2t/bc2f` now test VPU-STAT.VBS0 |
| (hardware accuracy) | VIF DMA chains sent tag vifcodes even with CHCR.TTE clear | Only when TTE is set (no effect on INFECTION, whose chains set TTE) |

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

## Best lead for the white screen (not fixed yet)

Every frame, from early boot onward, the game DMAs a 64 KB block to the GS
through VIF1:

```
[dma-trace] ch=0x10009000 chcr=0x145 tag id=3 (REF) qwc=4096 addr=0xec3d50
            vifcodes=0x51001000 (DIRECTHL, 4096 qw)  payload = all 0x01 bytes
```

The GS parses the `0x01` filler as GIF tags and gets ~2,000 PRIM writes per
packet with no vertices, which also leaves garbage in the TEX0/CLAMP context
registers. The buffer at `0xec3d50` was evidently allocated but never filled
with the GIF data the game expects. Next: find who builds/fills that buffer
(watch writes to `0xec3d50`, or trace the asset pipeline
`ccReadThread → ccGzipThread → ccDecodeThread`) and why it stays empty.
Reproduce with `PS2X_TRACE_GIF=1`.

## Suggested next steps

- Chase the `0xec3d50` filler buffer above.
- Confirm the title's expected input edge (Start) once something renders.
- Consider upstreaming the generic fixes (overlay mode, BC2, semaphores) to
  PS2Recomp.

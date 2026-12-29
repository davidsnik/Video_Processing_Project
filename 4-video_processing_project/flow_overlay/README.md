# flow_overlay: arrows drawn into the 60 frames/s video

This block draws the motion vectors as arrows directly into the 1280 × 720 video on its way to the HDMI output. The monitor keeps showing 60 frames per second. Python only sends 880 vectors per update; it no longer has to copy and redraw frames.

![Emulated monitor picture](../software_reference/results/hardware_arrows_walking.jpg)

*Picture from the PC emulator with real video and the hardware's drawing rules, not a photo of a monitor.*

**Status:** simulated, synthesized, and placed and routed with Vitis HLS / Vivado 2023.1. **It has not run on a board.**

## Where it sits

```
HDMI in ─> block_matching ─> frame buffers (axi_vdma) ─> flow_overlay ─> HDMI out
                 │                                            ▲
                 └── snapshot ──> Python: display filters ────┘ 880 vectors
```

It sits after the frame buffers, so frames that Python reads stay clean, and it also works on frames that Python writes. `block_matching` is not changed. The two blocks do not depend on each other.

## Interface

| Address | Name | Meaning |
|---|---|---|
| `0x10` | `control` | bit 0: show arrows, bit 1: which map to use. Taken over at the first pixel of a frame. 0 after loading = video unchanged |
| `0x18` | `status` | bits 0–1: the control bits in use now, bits 8–31: frames seen |
| `0x2000` | `arrows` | map 0: 880 words, left to right, then down |
| `0x3000` | `arrows` | map 1 |

A map word has the layout of a snapshot vector of `block_matching`: bits 0–7 signed dx, bits 8–15 signed dy, bit 16 = draw it. A filtered snapshot can be written as it is. Vectors beyond ±3 are not drawn.

Two maps: software fills the one that is not on screen and then switches, so a half-written map is never visible. `software_reference/flow_overlay.py` does this:

```python
from flow_overlay import FlowOverlay
from live_view import run_live
arrows = FlowOverlay(overlay.video.flow_overlay_0)
arrows.test_pattern()                 # all 49 arrows, to check the picture on the monitor
run_live(matcher, display=arrows)     # snapshots -> filters -> monitor
```

The arrow gets longer with the speed (11 to 27 pixels) but is not to scale, because it has to fit in its 32 × 32 block. Still blocks are left unmarked, as in the proposal; `FlowOverlay(ip, dots=True)` marks them with a blue dot. The pictures come from `software_reference/overlay_model.py`; `make_arrow_shapes.py` turns them into the table `arrow_shapes.h`.

The video must use 4 bytes per pixel (`PIXEL_RGBA`), as in our notebooks.

## Results

All with the 2023.1 tools, for the 142.86 MHz (7 ns) clock of the video stream.

| Check | Result |
|---|---|
| C test (`flow_overlay_tb.cpp`): all 49 vectors, both maps, switching, stream flags, wrong frame sizes | 0 wrong values. Nine errors put into the code on purpose were all found |
| Generated Verilog against the Python model (`rtl_check/`) | 0 of 926,720 pixels wrong at one pixel per clock; 0 of 307,200 wrong with random gaps and back-pressure |
| Video delay | 7 clock cycles (49 ns) |
| Placed and routed alone | timing met: setup slack +2.206 ns, hold +0.098 ns; 300 LUT, 802 flip-flops, 3 block RAMs, 0 DSP |
| Placed and routed in the whole design: base design + `block_matching` (417b049) + this block | all timing constraints met: setup slack +0.220 ns, hold +0.006 ns. The tightest path is inside the course's `axi_vdma`; paths ending in this block have at least 1.5 ns |
| `.hwh` file of that design, read with the PYNQ v2.5 parser (`software_reference/check_hwh.py`) | both blocks found, all registers at the offsets the Python code uses |
| Area of this block in the whole design | 257 LUT, 680 flip-flops, 3 block RAMs, 0 DSP |
| Area of the whole design | 17,125 LUT (32%), 27,988 flip-flops (26%), 62 block RAMs (44%), 39 DSP (18%) |

The whole-design run was a trial in a temporary copy of the course's base project, with the changes of `block_matching/build_overlay.tcl` made by hand; that script itself needs 2026.1 and was not run. The result is in `trial_bitstream/`. The bitstream that is committed on branch `optical_flow_block_matching_algo` does not contain this block.

## Try it on a board

`trial_bitstream/` holds the chip file from the whole-design run above, with both blocks in it. You do not need to build anything. **It has never been loaded on a board.** It is meant for a first try; the team's bitstream is still the one on branch `optical_flow_block_matching_algo`. Both have the same file names, because the notebook loads `block_matching.bit`, so never mix the `.bit` of one with the `.hwh` of the other.

1. Copy these seven files into one folder on the board:
   - from `software_reference/`: `Live_Demo.ipynb`, `live_view.py`, `flow_filters.py`, `of_ref.py`, `flow_overlay.py`
   - from `flow_overlay/trial_bitstream/`: `block_matching.bit`, `block_matching.hwh`
2. Connect a 1280 × 720, 60 Hz source to HDMI IN and a monitor to HDMI OUT.
3. In the notebook, run the first code cell, section 1 and section 8.

| When | What the monitor should show |
|---|---|
| After section 1 | The plain video |
| Section 8, first 5 seconds | [The test picture](../software_reference/results/hardware_arrows_test_picture.png) in the middle of the video. Every arrow points away from the blue dot |
| Section 8, next 20 seconds | Yellow arrows on the parts that move |

Nothing is stored in the chip: after switching the board off and on it is as before.

## Build and check

```
vitis_hls -f run_hls.tcl                                        # C test, synthesis, IP in build/hls/solution1/impl/ip
python rtl_check/run_rtl_check.py --vivado <Vivado 2023.1>      # simulates the generated Verilog
```

With the 2026.1 tools of `block_matching/build_overlay.sh` (not tried here, 2026.1 is not installed on this PC); the IP is then in `build/hls/hls/impl/ip`:

```
v++ -c --mode hls --config flow_overlay_hls_config.cfg --work_dir build/hls
vitis-run --mode hls --package --config flow_overlay_hls_config.cfg --work_dir build/hls
```

To add the block to the overlay, two changes in `block_matching/build_overlay.tcl` are enough:
1. add the folder of the exported IP to `repos`;
2. `source` `insert_overlay.tcl` from this folder just before `validate_bd_design`.

## Still to check on a board

- `arrows.self_check()` and `arrows.test_pattern()`: map memory, arrow directions, colours.
- How many updates per second Python reaches. In the emulator the arrows change 60 times per second if Python needs less than about 5 ms per update (copy, filter, write), and 30 times if it needs up to about 22 ms. The time on the board's processor is not measured. The video itself stays at 60 frames per second either way.
- How far the arrows lag behind the picture: one frame in the first case, two in the second, according to the emulator and the driver source.

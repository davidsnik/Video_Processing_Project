# Software reference for the optical-flow project

Python (NumPy) model of full-search block matching, plus scripts for test data, accuracy, speed, and checking the HLS block. Since 24 Dec also the code for the board side: a live view of the vectors, display filters, and an emulator of the block's registers to develop that code without a board.

## Two rule sets

The model was written before `block_matching/` (13 Dec) was on GitHub, so it started with its own rules. It now has both. **The hardware rules are the main ones**: they are what will run on the FPGA. The original rules are kept for comparison.

| | `rules="hls"` (hardware, main) | `rules="ref"` (original software design) |
|---|---|---|
| Downsampling | Every 4th pixel of every 4th row | Mean of each 4×4 tile |
| Trusted if | max − min ≥ 16, gap ≥ 64, best ≤ 1536 (defaults; settable from software since 21 Dec) | texture sum ≥ 128, gap ≥ 32, best ≤ 2000 |
| Search radius | 3 by default, 0–3 settable from software | 3 |
| (0,0) | Can be trusted ("reliably not moving") | Never shown |
| Output | 880 vectors + trusted bit, snapshot encoding | Colour overlay |

Every script takes `--rules hls` or `--rules ref` (default `ref` for backward compatibility). `RULES_TO_AGREE.md` lists the rules now followed, why the values look reasonable, and the open decisions (threshold registers, two optional improvements re-measured on top of the hardware rules). Not yet confirmed in a meeting with the hardware side.

## Check against the HLS code (15 Dec)

The teammate's `block_matching()` (commit `84c863f`) was run unchanged in Vitis HLS 2023.1 C simulation on 37 PNG frames: synthetic shifts, brightness change, too-fast motion (made from the course's `parrot.png`), and native 720p clips (Xiph stockholm, FourPeople). Every snapshot was dumped and compared with `rules="hls"`.

| | Result |
|---|---|
| `rules="hls"` vs HLS | **0 of 31,680 blocks differ** (36 frame pairs), vectors and confidence bits; frame IDs correct |
| `rules="ref"` vs HLS | 18.8% of blocks have a different vector, 15.1% are shown differently |

So `rules="hls"` can stand in for the hardware: tests and threshold experiments can run in Python and the results will be the same on the FPGA. Full output: `results/hls_check_csim.txt`. Four of the 36 pairs join two different sequences; they still match.

### Re-check after the settings register was added (23 Dec)

Commit `417b049` (21 Dec) added a `config_word` register (minimum contrast, minimum SAD gap, maximum mean SAD, search radius 0–3) and a control bit that selects it. `of_ref.py` now has the same settings (`flow_hls(..., min_contrast, min_gap, max_mean_sad, radius)`, `pack_settings()`), and `hls_check/` can pass a config word to the C simulation. The new `block_matching()` was run unchanged on 18 frames (17 pairs, 14,960 blocks per run, frame IDs correct in every run: synthetic shift, FourPeople, parkrun, Middlebury Walking), once per setting:

| Setting (contrast / gap / max mean SAD / radius) | Config word | Different vectors | Different confidence bits |
|---|---|---|---|
| Default 16 / 64 / 24 / 3 (control bit 2 clear) | none | 0 | 0 |
| 8 / 32 / 30 / 2 | `0x87802008` | 0 | 0 |
| 16 / 64 / 24 / 1 | `0x46004010` | 0 | 0 |
| 16 / 0 / 24 / 0 (gap test off) | `0x06000010` | 0 | 0 |
| 16 / 64 / 24 / 0 (no block trusted, as designed) | `0x06004010` | 0 | 0 |

Full output: `results/hls_check_csim_417b049.txt`. This is a smaller frame set than the 15 Dec run; the 36-pair set was not repeated. Only C simulation was run: no RTL co-simulation and nothing on a board.

## Results with the hardware rules (15 Dec)

### Synthetic tests (known motion, made from the course's `parrot.png`)

`wrong shown` = blocks a viewer would see with a wrong vector. Inner blocks, 11 frame pairs per test.

| Test | Hardware rules: right / wrong shown | Original rules: right / wrong shown |
|---|---|---|
| Whole picture shifts within ±3 | 69.9% / 0.0% | 84.6% / 0.0% |
| Nothing moves | 70.1% (trusted "not moving") / 0.0% | (0,0) never shown / 0.0% |
| Patch moves on still background | inside 100% / 0%; background 69.3% / 0% | inside 100% / 0% |
| Brightness ×1.2 every other frame, nothing moves | 8.6% / **10.7%** | 0% / **30.7%** |
| Shift of 4 (outside ±3), every vector wrong | 0% / **19.4%** | 0% / **40.6%** |
| Half-pixel motion | 6.3% / 0.9% | 6.2% / 1.5% |
| Flat area, stripes | nothing shown | nothing shown |

Files: `results/accuracy_parrot_hls.csv`, `results/accuracy_parrot_ref.csv`.

### Middlebury (real scenes with ground-truth flow)

Error in vector units (1 unit = 4 video pixels). `wrong>1` = shown blocks more than 1 unit off.

| Sequence | Hardware: shown / error of shown / wrong>1 | Original: shown / error of shown / wrong>1 |
|---|---|---|
| Dimetrodon | 19.7% / 0.48 / 0.0% | 30.1% / 0.48 / 0.5% |
| Grove2 | 58.8% / 0.47 / 2.1% | 70.3% / 0.49 / 3.2% |
| Grove3 | 71.7% / 0.57 / 10.4% | 74.1% / 0.60 / 11.8% |
| Hydrangea | 74.7% / 0.22 / 0.5% | 82.7% / 0.23 / 1.0% |
| RubberWhale | 45.9% / 0.35 / 0.7% | 48.7% / 0.42 / 1.9% |
| Venus | 39.5% / 0.46 / 4.3% | 48.0% / 0.53 / 7.9% |
| Urban2 (35% of motion outside ±3) | 21.6% / 2.09 / 7.6% | 31.6% / 3.22 / 16.3% |
| Urban3 (53% of motion outside ±3) | 17.6% / 2.44 / 11.7% | 28.4% / 2.36 / 18.3% |

Files: `results/accuracy_middlebury_hls.csv`, `results/accuracy_middlebury_ref.csv`. Middlebury images are 640×480 scaled to 720p, so their motion is also scaled about 2×.

### Real 720p video (no ground truth)

Four free Pexels clips at 50–60 frames per second, 120 consecutive frames each (no frames skipped, as with live HDMI). Real video has no answer, so `check_real_video.py` compares with OpenCV's Farneback flow, an independent method. Farneback is not ground truth either; agreement only means two different methods say the same.

| Clip | Camera | Trusted | Arrows shown | Arrows agreeing with Farneback |
|---|---|---|---|---|
| Quiet street, passing car | fixed | 41.7% | 0.4% | 87% |
| Busy intersection, cyclist and cars | fixed | 62.7% | 14.1% | **49%** |
| People on a crosswalk | moving | 77.2% | 48.7% | 98% |
| Close-up of walking feet | moving (tracking) | 30.4% | 25.0% | 84% |

File: `results/real_video_check_hls.txt`.

| Quiet street | Busy intersection |
|---|---|
| ![](results/hls_arrows_street.jpg) | ![](results/hls_arrows_intersection.jpg) |
| **Crosswalk** | **Walking** |
| ![](results/hls_arrows_crosswalk.jpg) | ![](results/hls_arrows_walking.jpg) |

**Demo video:** [`results/hls_arrows_demo_2x2.mp4`](results/hls_arrows_demo_2x2.mp4), all four clips side by side, 120 consecutive frames played at 30 fps (half speed for the 60 fps clips).

Arrow = trusted moving vector (drawn 4× longer than the motion), blue dot = trusted "not moving", nothing = not trusted. Made with `demo_arrows.py`, drawn in the same way as the notebook.

What they show:
- Fixed camera, plain scene: the background stays still and clean.
- Busy intersection: the cyclist and the red car get correct arrows, but **buildings with repeating windows produce wrong vertical arrows**. This is a limit of block matching (several positions look the same), not a coding error.
- Moving camera: near and far parts move in opposite directions (parallax). The arrows follow this, and Farneback agrees.

### Summary

- Works well: slow motion of textured objects, a still background, camera motion within ±12 video pixels per frame.
- Weak: repeating patterns (windows, fences), motion beyond ±12 pixels per frame, brightness changes.
- The hardware rules show fewer vectors than the original rules, but also about half as many wrong ones.

## Are the hardware thresholds reasonable?

`threshold_study.py` changes one threshold at a time from the hardware values and measures right and wrong shown blocks (`results/threshold_study_hls.csv`). It shows the trade-off; it does not pick values.

| Change | Middlebury right / wrong | Brightness test wrong | Too-fast test wrong |
|---|---|---|---|
| **Hardware: contrast 16, gap 64, max SAD 1536** | **38.0% / 4.8%** | **10.7%** | **19.4%** |
| gap 32 | 47.2% / 8.6% | 24.0% | 35.2% |
| gap 128 | 24.8% / 2.0% | 2.7% | 10.1% |
| contrast 8 | 39.9% / 4.8% | 11.9% | 19.4% |
| contrast 32 | 30.5% / 4.7% | 6.9% | 18.5% |
| max SAD 1024 | 37.1% / 3.9% | 8.0% | 15.9% |
| max SAD 2048 | 38.1% / 5.0% | 11.6% | 20.5% |
| 4×4 mean instead of subsampling | 34.0% / 4.0% | 12.3% | 21.2% |

Findings:
- **The gap is the main setting.** Doubling or halving it trades right vectors against wrong ones roughly one for one. 64 is a middle choice.
- **Contrast 16** removes few wrong vectors on these tests; lowering it to 8 gives slightly more right vectors. These test images have no camera noise, and on a real camera the contrast test also rejects noisy flat areas, so 16 is a safe value.
- **Max SAD** matters little between 1024 and 2048.
- **4×4 mean with the same thresholds** is not better here: averaging smooths the image, so the gaps get smaller and fewer blocks pass. It might help with camera noise, which these tests cannot measure.
- Conclusion: the hardware values are a reasonable middle. If wrong arrows are a problem in the demo, raise the gap first. Since commit `417b049` the thresholds are in a register, so this can be done from the notebook without a new bitstream.

## Display filters in Python (24 Dec)

`flow_filters.py` hides vectors after a snapshot has been read. Nothing changes in the hardware: the filters use only `dx`, `dy` and the trusted bit of the 880 blocks, so they run on the board's processor in the notebook.

| Filter | Shows a trusted vector only if |
|---|---|
| B: rim | neither `dx` nor `dy` reaches the search radius (−3 or +3 by default) |
| N: neighbours | at least 3 of the 8 neighbouring blocks have a vector within 1 in `dx` and `dy` |
| T: temporal | it is within 1 of the same block's vector in the previous frame pair |

`postfilter_study.py`: hardware rules, same data and scoring as the threshold study (`results/postfilter_hls.csv`). % of blocks shown with a right / wrong vector:

| Filter | Middlebury right / wrong | Shift within ±3: right | Brightness test: wrong | Too-fast test: wrong |
|---|---|---|---|---|
| none | 38.0% / 4.8% | 69.9% | 10.7% | 19.4% |
| B | 34.7% / 1.4% | 34.9% | 2.0% | 0.4% |
| N | 37.8% / 3.9% | 69.9% | 7.0% | 18.7% |
| **B + N** | **34.6% / 1.1%** | **34.9%** | **1.4%** | **0.2%** |

T needs an earlier pair, so it is measured on fewer pairs (Middlebury 6, synthetic 5 per test). On those: none 41.6% / 5.7%, 69.8%, 10.6%, 19.2%; T 41.0% / 4.2%, 0.0%, 0.0%, 14.4%; B + N + T 38.0% / 1.0%, 0.0%, 0.0%, 0.2%.

Real video, compared with Farneback flow (`check_real_video.py --filters`, `results/real_video_check_filters_hls.txt`):

| Clip | Arrows without filters: share of blocks, agreeing with Farneback | With B + N | Arrows removed, of which agreed with Farneback |
|---|---|---|---|
| Quiet street | 0.4%, 87.4% | 0.3%, 87.4% | 16, 14 |
| Busy intersection | 14.1%, 49.0% | 7.2%, **90.8%** | 1,765, 94 |
| Crosswalk | 48.7%, 97.7% | 48.2%, 98.6% | 146, 32 |
| Walking feet | 25.0%, 83.8% | 14.8%, 96.2% | 2,615, 1,724 |

Busy intersection, frames 60 → 61, without filters (left) and with B + N (right); made with `filter_picture.py`:

![](results/filters_intersection.jpg)

Findings:
- **Rim (B) removes most wrong vectors**: almost all from motion beyond the search range (19.4% → 0.4%), most from the brightness test, and the wrong vertical arrows on the building with repeating windows.
- **Its price is real motion of exactly 3 units.** In the shift test the right vectors halve (69.9% → 34.9%), and in the walking clip two thirds of the removed arrows agreed with Farneback. It is therefore a switch: `DisplayFilter(rim=False)`.
- **Neighbours (N)** is a small gain at almost no cost in right vectors.
- **Temporal (T)** removes the brightness errors completely, but it hides every vector when the motion changes from one frame to the next (shift test: 0.0% right). It is off by default.
- The live view uses B + N by default. With the search radius set below 3, the rim rule follows the radius in use.
- Decision B (a rim switch inside the hardware) is not needed for the demo any more; whether to add it anyway is open.

## Register emulator and live view (24 Dec)

### `sim_matcher.py`: the block's registers on a PC

`SimMatcher` stands in for `overlay.video.block_matching_0`: it offers `read()`, `write()` and `mmio.array` and answers like the hardware, with `of_ref.py` computing the vectors. `SimOverlay` adds stand-ins for `hdmi_in` and `hdmi_out`. Notebook code for the board can be written and tested with it.

It was checked against the HLS code. `hls_check/trace_tb.cpp` runs `block_matching()` of commit `417b049` in C simulation (Vitis HLS 2023.1) with a script of register writes over 24 frames: first request, a held result, cancelling with request 0, replacing a request in the middle of a frame, custom settings, reset, run off and on. `hls_check/compare_trace.py` runs the same script on the emulator. **At all 86 checkpoints `completed_id` and all 882 snapshot words are equal** (`results/sim_matcher_trace_417b049.txt`).

When results appear, as seen in this C simulation (pixel number within a frame, first pixel = 0):

| Event | Visible after pixel |
|---|---|
| Vector of block i stored in the snapshot RAM | 677 × (i + 1): block 0 after 677, block 879 after 595,760 |
| Older and newer frame ID stored | 595,761 and 595,762 |
| `completed_id` becomes the request ID | 595,774 of 921,600 (64.6% of the frame) |

What follows for Python code:
- A request written while frame j arrives is taken at the start of frame j+1 and gives the motion from frame j−1 to frame j.
- While a request is served, the snapshot RAM holds a mix of old and new vectors. Read it only when `completed_id` equals the request (as `read_motion()` in the notebook and `MotionReader` do).
- One map per frame (60 per second) is possible only if the next request is written before the next frame starts. With the standard 1280×720 60 Hz timing (750 lines per frame) that leaves about 6 ms; this is a calculation, not a measurement.

Not emulated: frames of the wrong size, a stalled video stream, AXI-Lite timing, the blanking interval.

### `live_view.py` and `Live_Demo.ipynb`: arrows on the video, continuously

`run_live()` repeats: read a snapshot, apply the display filters, take a video frame with `hdmi_in.readframe()`, draw the arrows, show the picture. It shows it in the notebook cell, in a desktop window, on the HDMI output, or not at all (to measure the snapshot rate alone). At the end it prints updates per second, the time per stage, the video frames per snapshot and the frame rate computed from the frame IDs.

- PC: `python live_view.py` (built-in scene) or `python live_view.py --video clip.mp4`. `--repeat 2` imitates a 30 frames/s source on a 60 Hz output.
- Board: copy the whole folder `4-video_processing_project` and open `Live_Demo.ipynb`. `find_bitstream()` finds the chip file in it: the trial file with the arrow block, or the team's `block_matching.bit`. The same notebook runs on a PC, where it uses the emulator.
- **Which frame is behind the arrows.** `readframe()` in the PYNQ driver (`pynq/lib/video/dma.py`) hands out the buffer two frames behind the one being written, and our design has 4 frame buffers (`C_NUM_FSTORES` in `block_matching.hwh`). Taken right after a snapshot, that is one of the two frames the vectors belong to. This is read from the driver source (PYNQ v3.0.1 and v2.5: the code of `readframe()` is the same, and v2.5 always uses 4 buffers) and built into the emulator; it has not been checked on a board.
- **30 frames/s sources.** A camera picture at 30 frames/s on a 60 Hz HDMI output repeats every frame, so every second frame pair is identical and its snapshot shows no motion. The viewer then asks again, timed so that the next pair starts an odd number of frames later (`MotionReader.wait_for_other_pairs`). In the emulator, 50% of the updates show motion without this and 100% with it. An untimed second request lands on an identical pair again when the Python loop takes between about 6 and 23 ms (emulator, tested at 9 and 21 ms).
- **Arrows drawn by the FPGA (29 Dec).** With the block in [`../flow_overlay`](../flow_overlay/README.md) in the bitstream, `run_live(matcher, display=FlowOverlay(overlay.video.flow_overlay_0))` leaves the drawing to the hardware: the monitor keeps its 60 frames per second and Python only sends the filtered vectors. On a PC, `python live_view.py --display overlay` shows the emulated monitor picture.

### `Board_Check.ipynb` and `board_check.py`: one run that tests the board (29 Dec)

For whoever has a board: [three steps](../README.md#try-it-on-a-board). The run goes on when a step fails, closes HDMI at the end and writes everything into one file, `board_check_result.html`.

| Step | What it answers |
|---|---|
| Motion search | Snapshots per second that Python can read (H10), and whether the chip sees 60 pictures per second |
| Chip against Python model | Takes five pictures in a row from the live video, computes the motion with `flow_hls()` and compares all 880 blocks with the snapshot, three times. No difference also confirms which frames a snapshot describes (H11). If something differs, the pictures and vectors are put into the file |
| Arrow block, test picture, live arrows | Memory test, frame counter and four questions to the person who sees the monitor |
| Software speed | The same calculation in NumPy and C on the board's processor, with and without drawing |

Does it notice faults? Nine were tried on the emulator: one wrong block in 880, red and blue exchanged, 30 pictures per second, a chip that does not answer, a 1080p source, a stuck memory bit and no video in the arrow block were all reported as problems. A chip file without the arrow block and a Python that is too slow to take five pictures in a row are reported as "not decided". Without a fault it reports no problem. `python board_check.py` is a rehearsal on a PC.

`test_board_code.py` holds 33 tests of this code against the emulator: `python -m pytest test_board_code.py`.

**Not verified: none of this has run on a board.** On the laptop the viewer reaches about 20 updates per second with drawing and 59 without, but that is the emulator on a PC and says nothing about the board's processor. Section 4 of `Live_Demo.ipynb` measures the real snapshot rate (item H10 of `MEETING_PREP.md`). The HDMI output mode uses `hdmi_out.writeframe`, which has not been tried with this design.

### Software versions on the board (24 Dec)

The board we used on 20 Nov reported `pynq.__version__` = 2.5. The build scripts of the PYNQ v2.5 image install Python 3.6 and take NumPy, OpenCV and Pillow from Ubuntu 18.04 packages, so they are old (probably NumPy 1.13, OpenCV 3.2, Pillow 5.1; these three were not read from the board). The course manual only says that the SD card holds "the latest PYNQ image"; whether the demo board has the same image is not known. Run `python3 -c "import pynq, sys, numpy, cv2; print(pynq.__version__, sys.version, numpy.__version__, cv2.__version__)"` on it once.

What was checked on a PC for that image:

| Check | Result |
|---|---|
| `test_board_code.py` under Python 3.6.13, NumPy 1.13.3, Pillow 5.1.0, OpenCV 3.3.1, IPython 7.16 (conda environment on Windows) | 33 passed; without OpenCV and IPython 30 passed, 3 skipped (29 Dec) |
| All code cells of `Live_Demo.ipynb` and `Board_Check.ipynb`, `python of_ref.py`, `python c_flow.py`, `bench.py` (NumPy, C, `--draw`), `live_view.py` in the same environment | run without error |
| `check_hwh.py`: the hardware-handoff parser of PYNQ v2.5 (`pynq/pl_server/hwh_parser.py`, run unchanged) on `block_matching/build/block_matching.hwh`, which Vivado 2026.1 wrote | It finds `video/block_matching_0` (0x43C8_0000, registers at 0x10, 0x18, 0x20, 0x28, memory at 0x1000), the video DMA with both interrupts, the `hdmi_in` and `hdmi_out` hierarchies; colour converter and pixel packer registers are where the v2.5 drivers write them |
| `pynq/lib/video/dma.py` v2.5 against v3.0.1 | `readframe()`, `writeframe()` and `tie()` have the same logic; reading frames while input and output are tied is supported (the output's buffer list follows the input's) |

To repeat the first two rows: `conda create -p py36env python=3.6 numpy=1.13.3 pillow=5.1.0 pytest opencv=3.3.1 ipython`.

Not covered: the ARM processor (speed, C compiler), the PYNQ drivers themselves on Python 3.6, loading the 2026.1 bitstream with PYNQ v2.5, and any video on a board.

## Software speed (24 Dec)

`bench.py` now times the hardware rules by default. One update = one 1280×720 frame in, the 880 result words of one snapshot out. Reading the frame from the video DMA and drawing are not included.

| Platform | Implementation | Time per update | Updates per second |
|---|---|---|---|
| Laptop (Intel Core Ultra 9 185H, Windows, Python 3.13, NumPy 2.3) | NumPy model, `--impl numpy` | 19.7 ms | 51 |
| Same laptop, gcc 6.2 `-O3 -march=native`, one thread | C, `--impl c` | 2.09 ms | 479 |
| Same laptop, WSL, gcc 13.3 `-O3 -march=native`, one thread | C, `--impl c` | 1.8 ms | 551 |
| PYNQ-Z2 processor (Cortex-A9) | NumPy and C | **not measured** | needs the board |
| FPGA block | hardware | one map per frame, complete 64.6% into the frame (C simulation) | up to 60 |

- `c_ref/block_match.c` is plain C without library calls or SIMD intrinsics. `python c_flow.py` builds it and compares it with `flow_hls`: equal words, best and second-best sums on 211,200 blocks, for search radii 0 to 3, on Windows and on Linux (x86-64).
- It has not been compiled for ARM: there is no cross compiler on this PC. On the board, `bench.py --impl c` first compares the C result with the NumPy model on the given frames and stops if they differ.
- On the board: `python3 bench.py --synthetic --impl c --rgba --label "PYNQ-Z2" --csv speed.csv`, and the same with `--impl numpy` (needs `gcc` on the board for the C version).
- `--rules ref` times the original software rules with the colour overlay as before (54 ms per update on this laptop).
- PC numbers of this section: `results/speed_pc.csv`.

**With drawing (`--draw`).** The course manual (6.1) asks for the frame rate of the software version's output stream. `--draw` adds one stage to an update: decode the words, apply the display filters, draw arrows and dots on the 1280×720 frame (`live_view.draw_motion`, OpenCV 4.12 here). One update is then one frame in and one frame with arrows out. The drawing time grows with the number of marks, so it depends on the video:

| Frames (RGBA, same laptop) | Marks per update | NumPy + drawing | C + drawing | of which drawing |
|---|---|---|---|---|
| Xiph FourPeople (little motion) | 8 arrows, 536 dots | 20.3 ms (49 per second) | 5.4 ms (185 per second) | 3.0 ms |
| Xiph parkrun (the camera follows a runner) | 305 arrows, 42 dots | 27.6 ms (36 per second) | 13.1 ms (76 per second) | 10.3 to 10.6 ms |
| `--synthetic` (every block moves) | 829 arrows, 21 dots | not recorded | 28.8 ms (35 per second) | 26.3 ms |

- Reading a frame from the video DMA and showing the result (HDMI or browser) are still not included; on the board `live_view.py` reports those per stage.
- These are laptop numbers (`results/speed_pc_draw.csv`); the board's processor is not measured.

## Files

| File | What it does |
|---|---|
| `of_ref.py` | The model. `flow_between(prev, cur, rules="ref" or "hls")`, `flow_hls()` (hardware settings as arguments), `pack_settings()` / `unpack_settings()` for the config word, `encode_snapshot()` / `decode_snapshot()`, colour overlay. Integer-only. `python of_ref.py` runs a self-test |
| `gen_test.py` | Synthetic test sequences with known motion (12 frames each, with `frames.txt` for streamulator and `gt.json`); frame extraction from video or `.y4m` |
| `view.py` | Colour overlay on a folder of frames (`--rules hls` or `ref`); threshold sweep; histograms |
| `eval.py` | Accuracy on the synthetic tests (`--rules`) |
| `eval_middlebury.py` | Endpoint error on the Middlebury flow data set (ground truth) (`--rules`) |
| `bench.py` | Software speed with per-stage timing; same script for PC and PYNQ ARM. `--rules hls` (default) or `ref`, `--impl numpy` or `c`, `--draw` adds drawing the arrows |
| `c_ref/block_match.c`, `c_flow.py` | The hardware rules in plain C and its ctypes loader with a self-check against `flow_hls` |
| `param_sweep.py` | Downsample 4 or 8 × radius 2, 3, 4 |
| `compare_hls.py` | Pixel comparison of streamulator output pictures. **Not useful for the current HLS block**, which does not change the picture; use `hls_check/` |
| `hls_check/` | Runs `block_matching()` in C simulation on PNG frames, dumps every snapshot, compares the vectors with `rules="hls"`; optional config word for non-default settings. Also `trace_tb.cpp` + `compare_trace.py`: register behaviour over time, compared with `sim_matcher.py` |
| `threshold_study.py` | Hardware rules: change one threshold at a time, count right and wrong vectors |
| `demo_arrows.py` | PC demo of what the board will show: hardware rules, arrows drawn on a 720p video |
| `experiments_performance.py` | Hardware rules with one design change at a time (pixel bits, search range, pyramid, averaging, finer blocks): accuracy and rough hardware cost |
| `check_real_video.py` | Real video without ground truth: compare with OpenCV Farneback flow; `--filters` adds the display filters |
| `flow_filters.py` | Display filters on a snapshot: rim, neighbours, temporal; `DisplayFilter` combines them (board and PC) |
| `postfilter_study.py`, `filter_picture.py` | Effect of the display filters on the test data; before/after picture of one frame pair |
| `sim_matcher.py` | Emulator of the block's registers and snapshot RAM, with stand-ins for `hdmi_in` / `hdmi_out` (PC) |
| `Board_Check.ipynb`, `board_check.py` | One run on the board that tests everything and writes one result file |
| `live_view.py`, `Live_Demo.ipynb` | Continuous view: snapshot, filters, arrows over the video, timing statistics (board and PC) |
| `flow_overlay.py` | Driver of the `../flow_overlay` block, which draws the arrows in the FPGA (board and PC) |
| `overlay_model.py` | The pictures and drawing rules of that block. The hardware's picture table is generated from it, and the hardware output is compared with it |
| `test_board_code.py` | Tests of `live_view.py`, `board_check.py`, `flow_overlay.py`, `flow_filters.py`, the emulator and the drawing stage of `bench.py` (pytest) |
| `check_hwh.py` | PC check that the PYNQ release on the board can read `block_matching.hwh` and finds the IP and registers the notebooks use |
| `experiments.py`, `experiments_filters.py` | Trials of optional improvements (not agreed) |
| `RULES_TO_AGREE.md` | Every rule shared by software and hardware, and what needs a decision |
| `change_proposal.md` | Two optional changes with data: block-mean removal, rim rejection |
| `results/` | Tables and example pictures |

Install: `pip install -r requirements.txt`. Test data is not in the repo (`data/` is ignored); see "Data".

## Earlier results with the original rules (`rules="ref"`)

- Synthetic shifts within ±3: 100% correct. Static scene: no vectors shown.
- PC speed (Python, full pipeline incl. overlay): about 12–24 flow updates per second.
- `change_proposal.md`: two optional fixes (brightness, too-fast), measured with these rules.

### Colour overlays

Colour = direction of motion (one colour per (dx, dy)); uncoloured blocks are not confident or not moving.

| Synthetic: one patch moves right on a still background | Rotating flowers (Middlebury Hydrangea) |
|---|---|
| ![](results/synthetic_moving_box.jpg) | ![](results/middlebury_Hydrangea.jpg) |
| **Person walking (Middlebury Walking)** | **Dog and person (Middlebury DogDance)** |
| ![](results/middlebury_Walking.jpg) | ![](results/middlebury_DogDance.jpg) |
| **Static camera, one person talking (Xiph Johnny)** | **Static camera, four people talking (Xiph FourPeople)** |
| ![](results/xiph_Johnny.jpg) | ![](results/xiph_FourPeople.jpg) |
| **Camera panning over a city (Xiph stockholm)** | **Camera following a runner (Xiph parkrun)** |
| ![](results/xiph_stockholm.jpg) | ![](results/xiph_parkrun.jpg) |

What they show:
- Synthetic patch and Hydrangea: correct direction; the still background stays clean.
- Walking: the person deforms, so neighbouring blocks disagree.
- Johnny and FourPeople: only 0.2% and 1.3% of blocks are shown; in FourPeople they are on the moving hands. Camera noise causes no false vectors on the background.
- stockholm: one colour for the pan, but a few buildings with regular windows get the opposite colour (repeating-pattern error).
- parkrun: ground and wall are consistent; thin branches are mostly not confident.

Middlebury images are 640×480 scaled to 720p, so their motion is also scaled about 2×. Xiph videos are native 1280×720.

## Data

Not committed. To reproduce:
- Synthetic: `python gen_test.py synth data/synth --image <photo>` (the course's `parrot.png` works).
- Middlebury: `other-color-allframes.zip` and `other-gt-flow.zip` from https://vision.middlebury.edu/flow/data/
- Xiph test videos (1280×720 `.y4m`): https://media.xiph.org/video/derf/ , then `python gen_test.py y4m <file> data/real/<name>`
- Pexels clips (free licence), 1280×720 files: quiet street https://www.pexels.com/video/peaceful-residential-street-with-passing-cars-39745438/ , intersection https://www.pexels.com/video/a-busy-downtown-intersection-in-montreal-4586095/ , crosswalk https://www.pexels.com/video/a-group-of-people-walking-across-a-street-with-a-sign-that-says-walkway-26178925/ , walking https://www.pexels.com/video/a-person-wearing-denim-jeans-and-brown-boots-7608207/ . Then `python demo_arrows.py <clip>.mp4 out/ --start 60` and `python check_real_video.py <clip>.mp4`.

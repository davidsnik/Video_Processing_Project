# Meeting preparation: software status, open decisions, next steps

Prepared from the software side. Hardware facts below were read from `block_matching.cpp` / `.h` at commit `84c863f`; line numbers refer to that version. Please correct anything that is wrong.

## 0. Update 23 Dec: after hardware commit `417b049`

The rest of this document is the 18 Dec version and is kept as written. Status of its items against commit `417b049` (21 Dec), from reading that commit:

| Item | Status |
|---|---|
| Decision A, H7: thresholds as registers | Done: one `config_word` register at `0x28` (contrast, gap, max mean SAD) and, in addition, search radius 0–3 |
| H8: registers start at 0 | Solved: control bit 2 selects `config_word`; with it clear the built-in defaults apply |
| H2: no project bitstream | Done: `block_matching/build/block_matching.bit` and `.hwh` (Vivado 2026.1) are in the repo. Not yet run on a board by the software side |
| H1 timing, H4 build reports | Open: no timing or utilization report in the repo (only `.bit` and `.hwh` are un-ignored) |
| H3 tool version | Open: build script unchanged, bitstream built with 2026.1 |
| H12 co-simulation | Open: config still uses `--interfaces-only`; no result recorded |
| Decision B (rim switch), C (mean removal), D (demo form) | Not in this commit |
| H5, H9, H10, H11 | Need a board |

Software side: `of_ref.py` and `hls_check/` follow the new interface; the new code matches the model in C simulation in 5 settings (README, "Re-check after the settings register was added").

### Update 24 Dec: software side

| Item | Status |
|---|---|
| Decision B (rim switch) | Available without a hardware change: a display filter in Python (`flow_filters.py`), switchable, on by default in the live view. Measured in README, "Display filters in Python": too-fast test wrong 19.4% → 0.4%, but right vectors of exactly 3 units are hidden too. A hardware switch is no longer needed for the demo |
| Decision D (demo form) | A continuous view exists: `live_view.py` and `Live_Demo.ipynb` draw arrows over the video, in the notebook or on the HDMI output. Tested with the register emulator only |
| H10 result rate | The measurement is ready (`Live_Demo.ipynb`, section 4). Needs a board |
| H11 which frames a snapshot describes | Confirmed again in C simulation with a register script (README, "Register emulator and live view"). On-board check still open |
| Software baseline for the speed comparison | `bench.py` times the hardware rules in NumPy and in C. PC numbers in the README; the board's processor is not measured yet |
| New tool | `sim_matcher.py` emulates the block's registers and snapshot RAM on a PC (equal to the C simulation at 86 checkpoints), so notebook code can be tested without a board |
| New question H13: PYNQ image on the board | The board the software side used on 20 Nov reported PYNQ v2.5 (Python 3.6, old NumPy and OpenCV), while the overlay is built with Vivado 2026.1. Checked on a PC: the v2.5 hardware-handoff parser reads `block_matching.hwh` and finds every IP and register the notebooks use (`check_hwh.py`), and `live_view.py`, `flow_filters.py`, `of_ref.py`, `bench.py` and the cells of `Live_Demo.ipynb` pass their tests under Python 3.6 with NumPy 1.13 (README, "Software versions on the board"). Open: which image is on the demo board, and has the 2026.1 bitstream been loaded with it? |
| Software frame rate with drawing (manual 6.1) | `bench.py --draw` times frame in → vectors → arrows drawn on the frame. Laptop: 20 to 28 ms per frame with NumPy, 5 to 13 ms with C, depending on how many arrows the video gives (README, "Software speed"). The board's processor is not measured yet |

### Update 29 Dec: arrows drawn by the FPGA

| Item | Status |
|---|---|
| Decision D (demo form) | New block [`../flow_overlay`](../flow_overlay/README.md): it draws the arrows into the 60 frames/s video on the HDMI output, as the proposal promises. Python only sends the filtered vectors, and `block_matching` is not changed. Simulated, placed and routed; **not run on a board**. A trial bitstream with both blocks is in `../flow_overlay/trial_bitstream/` |
| H1 timing, H5 block RAM of the whole design | Trial with Vivado 2023.1: base design + `block_matching` (417b049) + `flow_overlay` placed and routed. All timing constraints met (setup slack +0.220 ns, hold +0.006 ns). 17,125 LUT (32%), 27,988 flip-flops (26%), 62 block RAMs (44%), 39 DSP (18%). This does not prove the timing of the team's bitstream: that one was built with 2026.1 |
| H4 build reports | Of the trial: in `../flow_overlay/trial_bitstream/reports/`. Of the team's 2026.1 bitstream: still missing |
| First board run, H10, H11 | Prepared as one run: `Board_Check.ipynb` compares the chip with the Python model on live video, measures the rates and the board's processor, checks the arrow block and writes one result file. Needs someone with a board |
| To decide | Do we add the block to the overlay build? It takes two changes in `build_overlay.tcl` (listed in the block's README) |

## 1. Where we stand

| Item | Status |
|---|---|
| HLS block `block_matching` | Written, passes its own C simulation |
| Python model `of_ref.py` | Written; `rules="hls"` follows the HLS rules |
| Software vs hardware check | Unchanged `block_matching()` run in C simulation (Vitis HLS 2023.1) on 36 frame pairs: **0 of 31,680 blocks differ** |
| Accuracy tests with the hardware rules | Done (synthetic, Middlebury, four real 720p clips) |
| Bitstream (`.bit` + `.hwh`) for the project | **Not built yet** (the repo only has the adder overlay from the tutorial) |
| On-board test | Not done |
| Report, presentation | Not started |

## 2. What the hardware does, as read from the code

| Rule | Where | What the code does |
|---|---|---|
| Grayscale | `.cpp` 93–94 | `(77·R + 150·G + 29·B) >> 8` |
| Downsampling | `.cpp` 509–511 | Stores a pixel only when `x % 4 == 0` and `y % 4 == 0` → 320 × 180 |
| Frame memory | `.cpp` 25, 466–468 | Three block-RAM frame banks: one being captured, two being compared |
| Block and search | `.h` | 8 × 8 blocks, ±3 search, 49 candidates, 40 × 22 = 880 blocks |
| Cost | `.cpp` 173–187 | SAD, 8 differences per row, adder tree, 8-stage pipeline |
| Winner and second-best | `.cpp` 156–163 | Replace only if strictly smaller; ties keep the first and give gap 0 |
| Outside the image | `.cpp` 196–199 | Candidate ignored |
| Trusted if | `.cpp` 333–335 | max − min ≥ 16, second − best ≥ 64, best ≤ 1536; (0,0) allowed |
| Thresholds | `.h` | `constexpr`: fixed at build time |
| Video output | `.cpp` 537 | Pixel forwarded unchanged |
| Registers | `.cpp` 459–462 | control 0x10, request ID 0x18, completed ID 0x20, snapshot 0x1000 |
| Time budget | `.cpp` 472–475 | 677 steps per block, 595,774 steps per frame of 921,599 available (65%) |

Memory arithmetic (one byte per gray pixel):

| | Pixels | Size |
|---|---|---|
| Full frame | 1280 × 720 = 921,600 | ≈ 922 KB: does not fit in the chip's block RAM (140 × 36 Kb ≈ 600 KB) |
| Downsampled by 4 | 320 × 180 = 57,600 | 57.6 KB |
| Three frame banks | 172,800 | ≈ 173 KB; HLS synthesis estimates 96 BRAM_18K for them (34% of 280), see 4.3 |

So downsampling by 4 is forced by memory, and ±3 with 880 blocks is close to what fits in one frame time. Both are good points for the "design" part of the report.

## 3. How the software was tested

### Test data

| Data | What it is | Ground truth | Used for |
|---|---|---|---|
| Synthetic shifts | The course's `parrot.png`, shifted by a known amount | Exact (we set the shift) | Is the code right; one weakness per test |
| Middlebury | Research image pairs (640 × 480, scaled to 720p) | Per-pixel flow from the data set's authors (hidden fluorescent texture for real scenes, renderer output for synthetic ones) | Measured error on realistic scenes |
| Pexels clips | Four free 1280 × 720 videos at 50–60 frames per second | **None** | What a viewer will see; compared with OpenCV Farneback as a second opinion only |

How a synthetic shift avoids empty borders: the source picture is first resized to 1408 × 848, i.e. 64 spare pixels on every side. Each frame is a 1280 × 720 window cut from it; "content moves right by 8" means the window moves left by 8. Every pixel of every frame is real picture content, and nothing is padded or wrapped (`gen_test.py`, `load_big()` and `crop()`). The total shift is limited to the 64-pixel border. A shift of 8 video pixels is exactly 2 units after downsampling, so the expected vector is (2, 0) for every block.

Why 720p at 50–60 fps: the board's HDMI input is 1280 × 720 at 60 Hz, and the algorithm compares consecutive frames. A higher frame rate means less motion per frame, so more of it stays inside ±12 video pixels. The clips are processed frame by frame without skipping.

### How correctness is computed

- Synthetic: a block is right if its vector is within 0.5 unit of the known shift. We count blocks that are trusted and right, and trusted and wrong ("wrong shown").
- Middlebury: the per-pixel truth is averaged over each 32 × 32 block and compared with the block vector. Error = distance in units (1 unit = 4 video pixels); wrong = more than 1 unit off.
- Real clips: no truth. We report agreement with Farneback (within 1 unit). This is not accuracy.

### Results with the hardware rules

| Test | Right shown | Wrong shown |
|---|---|---|
| Shift within ±3 | 69.9% | 0.0% |
| Nothing moves | 70.1% trusted as "not moving" | 0.0% |
| Brightness ×1.2 every other frame, nothing moves | 8.6% | **10.7%** |
| Shift of 4 units (outside the range) | 0% | **19.4%** |
| Middlebury, six pairs with motion in range | 20–75% shown, mean error 0.2–0.6 unit | 0–10% |
| Middlebury Urban2/3 (35–53% of motion out of range) | 18–22% shown, error 2.1–2.4 | 8–12% |

Real clips: clean still background; correct arrows on a cyclist, cars and people; camera motion handled (98% and 84% agreement with Farneback); **wrong arrows on buildings with repeating windows** (49% agreement on that clip).

In the demo video (`results/hls_arrows_demo_2x2.mp4`): yellow arrow = trusted motion of that 32 × 32 block, drawn 4× longer than the real displacement; blue dot = trusted "not moving"; nothing = not trusted.

Known weaknesses, all properties of block matching rather than bugs: repeating patterns, motion above 12 px/frame, brightness changes, whole-pixel precision only.

## 4. Decisions for this meeting

### 4.1 Confirm (no work expected)

1. The rules in `RULES_TO_AGREE.md` Part 1 are final.
2. The interface in Part 2: registers, snapshot layout, a request at frame k returns frames k−2 → k−1.
3. Any change to `block_matching.cpp` is announced, so `hls_check/` can be re-run.

### 4.2 Decide

| # | Question | How it would be done | Data | Suggestion |
|---|---|---|---|---|
| A | Make the three thresholds AXI-Lite registers? | Add three arguments to `block_matching()`, one `s_axilite` pragma each (e.g. 0x28, 0x30, 0x38), use them in `confident_match()` (`.cpp` 330–338). Notebook writes 16 / 64 / 1536 after loading, because registers start at 0. Testbench and `hls_check/dump_tb.cpp` pass the values | `threshold_study.py`: the gap is the main knob (32 / 64 / 128 → right 47 / 38 / 25%, wrong 8.6 / 4.8 / 2.0% on Middlebury). Current values are a reasonable middle | Yes: small change, allows tuning on the board without a new bitstream |
| B | Hide vectors on the rim of the search window (\|dx\| = 3 or \|dy\| = 3)? | One more condition in `confident_match()` using `best_dx`, `best_dy`. Best as a spare bit of the control register so it can be switched during the demo | Too-fast wrong 19.4% → 0.4%; Middlebury wrong 4.8% → 1.4%; but real motion of exactly 3 units is hidden (shift test right 69.9% → 34.9%) | Add as a switch; choose the default on the board |
| C | Subtract the block mean before the SAD? | Changes `update_sad_pipeline()` (`.cpp` 115–215): block sums for the reference and every candidate, wider data. May affect the per-frame time budget and timing | Brightness wrong 10.7% → 0.2%; other tests unchanged | Not now; only if flicker is visible on the board |
| D | What does the final demo show? | Today: one static arrow plot per request in the notebook. Options: a refreshing plot, arrows drawn on a captured frame, or drawing in hardware on the HDMI output | Affects the presentation (2 points + vote bonus) | Discuss |
| E | Could the search be ±4? | 81 candidates instead of 49. Rough estimate ≈ 993 steps per block × 880 ≈ 874,000 of 921,599 per frame: almost no margin. **Estimate only, not verified** | Would raise the motion limit from 12 to 16 px/frame | Probably not; worth one sentence in the report as a trade-off |

### 4.3 Hardware numbers the report needs

The manual says frame rate alone is not a useful metric for the hardware (fixed 60 fps) and asks for latency and area. Grading has 1 point for "discussion of technical results, e.g. resource utilization and timing". After HLS synthesis and the Vivado run, please keep:

| Number | Where it comes from |
|---|---|
| LUT, FF, BRAM, DSP used by `block_matching_0`, and by the whole design, with % of the xc7z020 (53,200 LUT, 106,400 FF, 140 BRAM36, 220 DSP) | Vivado utilization report after implementation (hierarchical) |
| Timing: worst negative slack at the 7 ns / 142 MHz video clock, met or not | Vivado timing summary |
| HLS estimates: clock period, interval (one pixel per clock?), resource estimate | HLS C-synthesis report |
| Video latency added by the block (clock cycles from `src` to `dst`) | HLS report or co-simulation |
| Result latency: how many frames between motion and its vector being readable; snapshots per second Python can actually read | Design (k−2 → k−1) + measurement in the notebook |
| Power estimate (optional) | Vivado power report |
| Build time (optional, for the reflection) | Logs |
| Software speed on the board's ARM | `python3 bench.py --synthetic` on the board |
| Software speed on a PC | Already measured: 12–24 updates/s |

#### HLS estimates already available (software side, 17 Dec)

C synthesis of the unchanged `block_matching.cpp` (commit `84c863f`) in Vitis HLS **2023.1**, part xc7z020clg400-1, 7 ns clock. No errors. Full report: `results/block_matching_csynth_2023.1.rpt`.

| Item | Estimate | Share of the chip |
|---|---|---|
| LUT | 7,361 | 13% |
| FF | 3,888 | 3% |
| BRAM_18K | 98 (96 for the three frame banks, 2 for the AXI-Lite snapshot) | 35% |
| DSP | 2 | < 1% |
| Interval | 1 (one pixel per clock) | |
| Video latency | 5 clock cycles (35 ns) | |
| Clock | 6.957 ns estimated for a 7 ns target (Fmax ≈ 143.7 MHz, needed 142.9 MHz) | |

- Memory is the main cost; logic is small, so changes A and B have plenty of room.
- **Timing is tight** in this estimate (0.04 ns margin). HLS timing estimates are rough: did the Vivado implementation meet timing in your build? This also makes change C (mean removal) risky.
- These are HLS estimates from 2023.1; the report should use the Vivado post-implementation numbers, and 2026.1 may give slightly different ones.

### 4.4 Tools and deliverables

- `build_overlay.sh` needs Vitis/Vivado **2026.1** (`vitis-run`, `v++`). The course and the lab machines use 2023.1 (`vitis_hls`). The C++ itself runs fine in 2023.1 C simulation. Who builds the bitstream, and with which version?
- The manual (6.3) requires the submission to include **the bitstream, the `.hwh` file and a notebook**, so the staff can load it on a board directly. These must be committed.
- Deliverables: Python code, HLS code, report (functionality, experimental results, reflection).

### 4.5 Hardware questions and issues found so far (checklist)

Collected from reading the code, the C simulation and the HLS synthesis run on the software side.

| # | Issue or question | Why it matters | Found by |
|---|---|---|---|
| H1 | **Timing is tight**: HLS estimates 6.957 ns for a 7 ns clock. Did Vivado implementation meet timing (worst negative slack ≥ 0)? | If timing fails, the video can glitch on the board | HLS synthesis, 2023.1 |
| H2 | **No project bitstream exists yet**; the repo only has the tutorial's adder overlay | Nothing can be tested on a board, and the submission needs `.bit` + `.hwh` | Repo |
| H3 | **Tool version**: `build_overlay.sh` uses 2026.1 commands (`vitis-run`, `v++`); the course uses 2023.1 | Teaching staff and other team members may not be able to rebuild | Build script |
| H4 | **Build reports are not in the repo** (`build/`, `*.log` are git-ignored) | The report needs utilization, timing and latency numbers; please save the Vivado reports somewhere shared | Repo |
| H5 | **Block RAM**: 98 of 280 BRAM_18K (35%) in the HLS estimate, almost all for the three frame banks. How much does the whole design (base video pipeline + our block) use? | Limits any extra buffering, e.g. drawing in hardware | HLS synthesis |
| H6 | **Time budget**: 595,774 of 921,599 steps per frame are used (65%) | Limits a larger search range or more work per block | Code comment, `.cpp` 472–475 |
| H7 | **Thresholds are constants** | Every tuning step costs a full rebuild (see decision A) | `.h` |
| H8 | If thresholds become registers, they **start at 0**, so every block is trusted until Python writes the values | Notebook must write defaults right after loading the overlay | Design note for decision A |
| H9 | **Subsampling without filtering** keeps camera noise and can alias fine patterns | Untested: our test images have no camera noise. Watch for flickering vectors on flat areas on the board | Code + tests |
| H10 | **Result rate**: one snapshot per request, read by Python over AXI-Lite (882 words) | How many motion fields per second can the notebook really show? Needed for the software-vs-hardware comparison | Design |
| H11 | **Which frames a snapshot describes** (k−2 → k−1) was only checked in C simulation | On the board, check with a known moving pattern | C simulation |
| H12 | **Co-simulation**: the config runs it with `--interfaces-only`. Did C/RTL co-simulation pass? | Confirms the generated hardware behaves like the C++ | Config file |

Not issues: C simulation of the unchanged code matches the Python model on all 31,680 blocks; logic use is small (13% LUT, 3% FF), so decisions A and B fit easily.

### 4.6 Where a change is made in the build flow

Build flow: C simulation (HLS) → C synthesis (HLS) → [co-simulation] → export IP (HLS) → insert IP in the video design (Vivado) → synthesis → implementation → bitstream (Vivado) → copy `.bit` + `.hwh` to the board → notebook.

| What changes | Files | Steps that must be re-run | Rough time |
|---|---|---|---|
| Threshold values while they are `constexpr` | `block_matching.h` (`MIN_CONTRAST`, `MIN_SAD_GAP`, `MAX_MEAN_SAD`); software: `HLS_*` constants in `of_ref.py` | Everything from C simulation to bitstream, then copy to the board | Vivado alone ≈ 15 min or more (manual 6.2.2) |
| Threshold values once they are registers (decision A) | Only the notebook: `matcher.write(offset, value)` | Nothing | Seconds, on the running board |
| A new switch or register (decisions A, B) | `block_matching.h` + `.cpp` (argument, `s_axilite` pragma, logic), testbench, notebook; software: `of_ref.py`, `hls_check/dump_tb.cpp` | Full flow, once | One full build |
| Structure: block size, search radius, downsampling | `.h` and `.cpp` (`static_assert` stops a constants-only change; pipeline, buffers and time budget must be redesigned) | Full flow + new timing/resource check | Days of work |
| Vivado-only: wiring, address, clock | `build_overlay.tcl` | Vivado steps only (IP unchanged) | One Vivado run |
| Drawing, how often Python reads, demo | `Block_Matching.ipynb` | Nothing in hardware | Seconds |

So yes: any change to the hardware logic starts again in Vitis HLS and goes through the whole flow. That is why:
1. try a change in Python first (`of_ref.py` with `rules="hls"`; seconds, and proven identical to the hardware),
2. then C simulation + `hls_check/` (minutes),
3. only then build a bitstream,
4. and make anything we want to tune on the board a register (decision A) or a control bit (decision B).

### 4.7 Options to improve performance (software study, 18 Dec)

What limits us today (HLS estimate + code): **computation time** (65% of each frame used, sequential rows), then **display** (Python reads one snapshot and draws a static plot). Memory (35% BRAM) and logic (13% LUT) still have room.

Each option below changes one thing from the hardware rules. Measured with `experiments_performance.py` (`results/experiments_performance.csv`). "Right / wrong" = % of blocks shown with a right / wrong vector. Synthetic = parrot shifted 0–24 px per frame (half of the pairs move faster than today's 12 px limit, so this set is chosen to show the effect of a larger range). Noisy = the same with camera-like noise (Gaussian, σ 4). Brightness = ×1.2, no motion (every shown non-zero vector is wrong). Frame time and memory are **rough estimates, not synthesized**: "seq" = today's architecture (one candidate row per step), "par" = all horizontal shifts of a row computed at once.

| Option | Synthetic right / wrong | Noisy right / wrong | Brightness wrong | Middlebury right / wrong | Frame time seq / par | Frame memory (3 banks) |
|---|---|---|---|---|---|---|
| **Hardware today** (±3, 8 bit, every 4th pixel) | 35.2 / 9.7 | 18.9 / 8.5 | 10.8 | 38.0 / 4.8 | 65% / 33% | 173 KB |
| 6-bit pixels | 35.3 / 10.0 | 18.7 / 8.7 | 12.0 | 38.9 / 4.9 | same | 130 KB |
| 4-bit pixels | 35.5 / 12.4 | 17.8 / 12.4 | 17.6 | 39.7 / 6.3 | same | 86 KB |
| Search ±5 | 61.6 / 2.9 | 33.1 / 2.5 | 5.1 | 38.3 / 4.3 | 132% / 48% | 173 KB |
| **Search ±7** | **70.1 / 0.0** | **37.5 / 0.0** | 4.1 | 38.2 / 3.4 | 227% / 66% | 173 KB |
| Pyramid (±3 on 1/8 image, then ±1) | 62.6 / 2.5 | 35.4 / 2.2 | 11.1 | 36.0 / 7.3 | 41% / 28% | 216 KB |
| 4×4 mean instead of every 4th pixel | 30.2 / 10.6 | **24.2** / 10.4 | 12.0 | 34.0 / 4.0 | same | 173 KB |
| Every 2nd pixel (16 px blocks), 4-bit | 14.3 / 10.5 | 5.9 / 11.2 | 13.6 | 26.0 / 4.0 | 264% / 133% | 346 KB |

What this says:
- **A larger search range is the biggest gain** for fast motion: ±7 shows twice as many right vectors on the synthetic set and no wrong ones, because motion up to 28 px per frame is now inside the range. It does not fit in a frame with today's sequential search (227%); computing a whole row of shifts in parallel would bring it to ≈ 66%. Cost: much more SAD logic (we use 13% LUT today) and a harder timing target (already tight). On Middlebury, where motion is mostly within range, the gain is small.
- **6-bit pixels are free**: no measurable loss, 25% less frame memory. Only useful if we need the memory (e.g. drawing in hardware, larger windows). 4-bit is clearly worse.
- **4×4 mean helps against camera noise** (+5 points of right vectors on the noisy set), slightly worse on clean images. Worth it if the board shows noisy, flickering vectors (H9).
- **Pyramid** is cheap and extends the range, but on real scenes it adds wrong vectors (7.3% on Middlebury), because a wrong coarse guess cannot be fixed. Parallel ±5/±7 is the cleaner way.
- **Finer blocks** (every 2nd pixel) are worse everywhere and do not fit in time: not worth it.
- **Drawing in hardware on the HDMI output** (built on 29 Dec, see `../flow_overlay`) cannot be measured here, but it changes what people see the most: a live 60 fps overlay instead of a static plot. The vectors for frames k−2 → k−1 are ready when frame k starts, so frame k can be coloured as it streams through. The colour table `flow_lut.h` from the software side already exists. Cost: 880 vectors stored in the block, one look-up and blend per pixel.

Suggested order: (1) hardware drawing for the demo, (2) parallel search with ±5 or ±7 if time and timing allow, (3) 4×4 mean only if noise is a problem on the board, (4) 6-bit pixels only if memory runs short. Not recommended: finer blocks, 4-bit pixels, external DDR (adds VDMA synchronisation and memory latency, while computation, not memory, is the limit).

## 5. Trade-offs to explain in the report and presentation

Grading: design + background research 3, software + hardware implementation 3, technical results 1, report quality 1, presentation 2, plus a vote bonus.

| Trade-off | What we chose | Evidence we have |
|---|---|---|
| Memory vs resolution | Downsample by 4 | Full frame 922 KB does not fit; 57.6 KB per frame does |
| Search range vs work per frame | ±3 | 65% of the frame time used; ±4 would leave almost none |
| Resolution / block size vs accuracy | 320 × 180, 8 × 8 | `param_sweep.py`: downsample 8 gives larger error and more wrong vectors |
| Vectors shown vs wrong vectors | contrast 16, gap 64, max SAD 1536 | `threshold_study.py` |
| Improvement vs hardware cost | B cheap, C expensive | Section 4.2 |
| Software vs hardware | Matching in hardware, drawing in Python | PC and ARM software speed vs 60 fps hardware; area and timing from Vivado |
| Subsampling vs averaging | Subsampling (no adders, no line buffer) | Averaging is slightly worse on clean images, better with camera-like noise (4.7) |
| Range vs parallel hardware | ±3, sequential | ±7 doubles right vectors on fast motion but needs parallel SAD (4.7) |

## 6. Proposed next steps

| Step | Owner |
|---|---|
| Confirm rules and interface; decide A–D | All, this meeting |
| Implement A and B (if agreed) in HLS; update testbench and notebook | Hardware |
| Mirror A and B in `of_ref.py`; re-run `hls_check/` on the new code | Software |
| Build the bitstream; commit `.bit`, `.hwh`, notebook | Hardware |
| Board test with a live HDMI source; run `bench.py` on the board | Whoever has a board |
| Collect the numbers of section 4.3 | Hardware |
| Report: background and design, software, hardware, results, reflection | Split in the meeting |
| Presentation: pipeline overview, main challenges, live demo; pick the video source | Split in the meeting |
| Agree on dates for each step | All |

## 7. Assumptions on the software side that are not verified

- Pixel byte order and the k−2 → k−1 timing were read from the code and checked in C simulation only, not on a board.
- The ±4 estimate is a back-of-envelope number. Resource and timing figures are HLS estimates, not Vivado results.
- Camera noise was only simulated (Gaussian, σ 4); a real camera may differ.
- Frame-time and memory numbers in 4.7 are rough estimates; parallel search has not been designed or synthesized.
- Hardware cost of B and C is an estimate, not synthesized.

# Meeting preparation: software status, open decisions, next steps

Prepared from the software side. Hardware facts below were read from `block_matching.cpp` / `.h` at commit `84c863f`; line numbers refer to that version. Please correct anything that is wrong.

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
| Subsampling vs averaging | Subsampling (no adders, no line buffer) | Averaging with the same thresholds was not better on our noise-free tests; camera noise untested |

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
- Test images have no camera noise; behaviour with a real camera is untested.
- Hardware cost of B and C is an estimate, not synthesized.

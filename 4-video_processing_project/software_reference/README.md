# Software reference for the optical-flow project

Python (NumPy) model of full-search block matching, plus scripts for test data, accuracy, speed, and checking the HLS block.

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

## Files

| File | What it does |
|---|---|
| `of_ref.py` | The model. `flow_between(prev, cur, rules="ref" or "hls")`, `flow_hls()` (hardware settings as arguments), `pack_settings()` / `unpack_settings()` for the config word, `encode_snapshot()` / `decode_snapshot()`, colour overlay. Integer-only. `python of_ref.py` runs a self-test |
| `gen_test.py` | Synthetic test sequences with known motion (12 frames each, with `frames.txt` for streamulator and `gt.json`); frame extraction from video or `.y4m` |
| `view.py` | Colour overlay on a folder of frames (`--rules hls` or `ref`); threshold sweep; histograms |
| `eval.py` | Accuracy on the synthetic tests (`--rules`) |
| `eval_middlebury.py` | Endpoint error on the Middlebury flow data set (ground truth) (`--rules`) |
| `bench.py` | Software speed with per-stage timing; same script for PC and PYNQ ARM |
| `param_sweep.py` | Downsample 4 or 8 × radius 2, 3, 4 |
| `compare_hls.py` | Pixel comparison of streamulator output pictures. **Not useful for the current HLS block**, which does not change the picture; use `hls_check/` |
| `hls_check/` | Runs `block_matching()` in C simulation on PNG frames, dumps every snapshot, compares the vectors with `rules="hls"`; optional config word for non-default settings |
| `threshold_study.py` | Hardware rules: change one threshold at a time, count right and wrong vectors |
| `demo_arrows.py` | PC demo of what the board will show: hardware rules, arrows drawn on a 720p video |
| `experiments_performance.py` | Hardware rules with one design change at a time (pixel bits, search range, pyramid, averaging, finer blocks): accuracy and rough hardware cost |
| `check_real_video.py` | Real video without ground truth: compare with OpenCV Farneback flow |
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

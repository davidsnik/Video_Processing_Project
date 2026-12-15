# Software reference for the optical-flow project

Python (NumPy) model of full-search block matching, plus scripts for test data, accuracy, speed, and checking the HLS block.

## Two rule sets

The model was written before `block_matching/` (13 Dec) was on GitHub, so it started with its own rules. It now has both:

| | `rules="ref"` (default) | `rules="hls"` |
|---|---|---|
| Purpose | Original software design; all accuracy results below use it | Same rules as `block_matching.cpp`, to check the hardware |
| Downsampling | Mean of each 4×4 tile | Every 4th pixel of every 4th row |
| Confidence | texture ≥ 128, gap ≥ 32, best ≤ 2000, (0,0) never shown | max − min ≥ 16, gap ≥ 64, best ≤ 1536, (0,0) allowed |
| Output | Colour overlay | 880 vectors + confidence bits, same encoding as the snapshot RAM |

Nothing has been agreed with the hardware side yet. `RULES_TO_AGREE.md` lists every rule, what each code does today, and what needs a decision.

## Check against the HLS code (15 Dec)

The teammate's `block_matching()` (commit `84c863f`) was run unchanged in Vitis HLS 2023.1 C simulation on 37 PNG frames: synthetic shifts, brightness change, too-fast motion (made from the course's `parrot.png`), and native 720p clips (Xiph stockholm, FourPeople). Every snapshot was dumped and compared with `rules="hls"`.

| | Result |
|---|---|
| `rules="hls"` vs HLS | **0 of 31,680 blocks differ** (36 frame pairs), vectors and confidence bits; frame IDs correct |
| `rules="ref"` vs HLS | 18.8% of blocks have a different vector, 15.1% are shown differently |

So `rules="hls"` can stand in for the hardware: tests and threshold experiments can run in Python and the results will be the same on the FPGA. Full output: `results/hls_check_csim.txt`. Four of the 36 pairs join two different sequences; they still match.

Moving vectors marked confident on two hard synthetic cases (first 6 frames, border blocks excluded):

| Test | `rules="ref"` | `rules="hls"` |
|---|---|---|
| Nothing moves | 0.0% | 0.0% |
| Brightness ×1.2 every other frame (should be 0%) | 30.8% | 10.7% |
| Shift of 4, outside the range (all wrong) | 41.1% | 19.5% |
| Shift within range (correct) | 84.4% | 69.8% |

The hardware thresholds are stricter: fewer false vectors, but also fewer correct ones.

## Files

| File | What it does |
|---|---|
| `of_ref.py` | The model. `flow_between(prev, cur, rules="ref" or "hls")`, `flow_hls()`, `encode_snapshot()` / `decode_snapshot()`, colour overlay. Integer-only. `python of_ref.py` runs a self-test |
| `gen_test.py` | Synthetic test sequences with known motion (12 frames each, with `frames.txt` for streamulator and `gt.json`); frame extraction from video or `.y4m` |
| `view.py` | Overlay on a folder of frames; threshold sweep; histograms |
| `eval.py` | Accuracy on the synthetic tests |
| `eval_middlebury.py` | Endpoint error on the Middlebury flow data set (ground truth) |
| `bench.py` | Software speed with per-stage timing; same script for PC and PYNQ ARM |
| `param_sweep.py` | Downsample 4 or 8 × radius 2, 3, 4 |
| `compare_hls.py` | Pixel comparison of streamulator output pictures. **Not useful for the current HLS block**, which does not change the picture; use `hls_check/` |
| `hls_check/` | Runs `block_matching()` in C simulation on PNG frames, dumps every snapshot, compares the vectors with `rules="hls"` |
| `experiments.py`, `experiments_filters.py` | Trials of optional improvements (not agreed) |
| `RULES_TO_AGREE.md` | Every rule shared by software and hardware, and what needs a decision |
| `change_proposal.md` | Two optional changes with data: block-mean removal, rim rejection |
| `results/` | Tables and example pictures |

Install: `pip install -r requirements.txt`. Test data is not in the repo (`data/` is ignored); see "Data".

## Results so far (`rules="ref"`, default thresholds)

- Synthetic whole-picture shifts within ±3: 100% correct. Static scene: no vectors shown.
- Middlebury pairs with motion in range: mean endpoint error 0.3–0.6 working pixels (`results/accuracy_middlebury.csv`).
- Native 720p test videos (Xiph.org): with a static camera the background stays clean.
- PC speed (Python, full pipeline incl. overlay): about 15–24 flow updates per second.
- Known weaknesses: brightness changes (≈30% false vectors at ×1.2), motion above 12 px/frame (wrong vectors), integer precision only. `change_proposal.md` has two low-cost fixes and their side effects.

These numbers have not been re-measured with `rules="hls"`.

## Example overlays (`rules="ref"`, default thresholds)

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

# Software reference for the optical-flow project

Python (NumPy) model of full-search block matching, plus scripts for test data, accuracy, speed and comparison with the HLS output.

**Status:** written before `block_matching/` (13 Dec) was on GitHub. The core idea and sizes match the HLS design, but several rules differ (see below). Before using this to check the hardware, we need to agree on one set of rules.

## Files

| File | What it does |
|---|---|
| `of_ref.py` | The model: grayscale, downsample, 8×8 SAD block matching with radius 3, confidence test, colour overlay. Integer-only. `python of_ref.py` runs a self-test |
| `gen_test.py` | Synthetic test sequences with known motion (12 frames each, with `frames.txt` for streamulator and `gt.json`); frame extraction from video or `.y4m` |
| `view.py` | Overlay on a folder of frames; threshold sweep; histograms |
| `eval.py` | Accuracy on the synthetic tests |
| `eval_middlebury.py` | Endpoint error on the Middlebury flow data set (ground truth) |
| `bench.py` | Software speed with per-stage timing; same script for PC and PYNQ ARM |
| `param_sweep.py` | Downsample 4 or 8 × radius 2, 3, 4 |
| `compare_hls.py` | Pixel-by-pixel comparison of streamulator output frames with the model |
| `experiments.py`, `experiments_filters.py` | Trials of optional improvements (not part of the agreed rules) |
| `change_proposal.md` | Two optional changes with data: block-mean removal, rim rejection |
| `RULES_TO_AGREE.md` | Every rule software and hardware must share: which already match, which to decide |
| `results/` | Tables from the runs below |

Install: `pip install -r requirements.txt`. Test data is not in the repo (`data/` is ignored); see "Data".

## Differences from `block_matching/block_matching.cpp`

| Item | This model (`of_ref.py`) | HLS (`block_matching.cpp`) |
|---|---|---|
| Grayscale | `(77R + 150G + 29B) >> 8` | same |
| Downsample to 320×180 | mean of each 4×4 tile (sum >> 4) | keep every 4th pixel of every 4th row |
| Block, radius, block count | 8×8, ±3, 40×22 = 880 | same |
| Cost | SAD, block from older frame searched in newer frame | same |
| Out-of-image candidates | ignored | ignored (same result) |
| Candidate order / ties | (0,0) first, then raster; first minimum wins | raster from (−3,−3); first minimum wins; a tie fails the gap test anyway |
| Texture test | Σ\|pixel − block mean\| ≥ 128 | max − min ≥ 16 |
| Gap test | second − best ≥ 32 | second − best ≥ 64 |
| Match test | best ≤ 2000 | best ≤ 1536 |
| (0,0) vectors | never shown | can be confident ("reliable stationary") |
| Output | colour overlay on the video | video unchanged; 880 vectors in snapshot RAM, arrows drawn in Python |
| Timing | — | vectors for frames k−2 → k−1, on request |

Consequences:
- `compare_hls.py` compares output pictures, but the HLS block forwards the video unchanged. A vector-level comparison against the snapshot (or the testbench) is needed instead.
- The colour overlay and `flow_lut.h` are not used by the current HLS design.
- The accuracy numbers below were made with this model's rules, not the HLS rules.

Full list: `RULES_TO_AGREE.md`.

Suggested next step: add a "HLS rules" mode to `of_ref.py` (subsampling, max−min contrast, 64 / 1536 thresholds, raster order, (0,0) allowed) and compare its vectors with the testbench and with snapshots from the board. Whichever rules we keep, both sides should use the same ones.

## Results so far (this model's rules, default thresholds)

- Synthetic whole-picture shifts within ±3: 100% correct. Static scene: no vectors shown.
- Middlebury pairs with motion in range: mean endpoint error 0.3–0.6 working pixels (`results/accuracy_middlebury.csv`).
- Native 720p test videos (Xiph.org): with a static camera the background stays clean.
- PC speed (Python, full pipeline incl. overlay): about 15–24 flow updates per second.
- Known weaknesses: brightness changes (≈30% false vectors at ×1.2), motion above 12 px/frame (wrong vectors), integer precision only. See `change_proposal.md` for two low-cost fixes and their side effects.

## Example overlays (this model, default thresholds)

Colour = direction of motion; blocks without colour are not confident or not moving.

| Rotating flowers (Middlebury Hydrangea) | Person walking (Middlebury Walking) |
|---|---|
| ![](results/middlebury_Hydrangea.jpg) | ![](results/middlebury_Walking.jpg) |
| **Static camera, people talking (Xiph FourPeople)** | **Camera panning over a city (Xiph stockholm)** |
| ![](results/xiph_FourPeople.jpg) | ![](results/xiph_stockholm.jpg) |

In stockholm a few buildings with regular windows get the opposite colour: a repeating-pattern error.

## Data

Not committed. To reproduce:
- Synthetic: `python gen_test.py synth data/synth --image <photo>` (the course's `parrot.png` works).
- Middlebury: `other-color-allframes.zip` and `other-gt-flow.zip` from https://vision.middlebury.edu/flow/data/
- Xiph test videos (1280×720 `.y4m`): https://media.xiph.org/video/derf/ , then `python gen_test.py y4m <file> data/real/<name>`

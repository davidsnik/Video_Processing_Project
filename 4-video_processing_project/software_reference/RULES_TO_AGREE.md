# Rules to agree between software and hardware

The Python model (`of_ref.py`) and the HLS block (`block_matching/block_matching.cpp`) must follow the same rules, otherwise their vectors cannot be compared.

**How this list was made:** by reading both pieces of code (HLS version of 13 Dec). Nothing here has been discussed or agreed yet. "Same in both codes" only means the two implementations happen to do the same thing today.

`of_ref.py` now has two rule sets:
- `rules="ref"`: the original software rules (default).
- `rules="hls"`: a copy of the rules in `block_matching.cpp`, written so the vectors can be checked against the hardware.

---

## Part 1. Same in both codes (please confirm)

| # | Rule | Value in both codes | Where in the HLS code |
|---|---|---|---|
| S1 | Pixel format | 32-bit word: R = bits [7:0], G = [15:8], B = [23:16], [31:24] unused | `block_matching.h`, `pixel_t` |
| S2 | Frame size | 1280 × 720 | `FRAME_WIDTH`, `FRAME_HEIGHT` |
| S3 | Grayscale | `Y = (77·R + 150·G + 29·B) >> 8` (integer, truncating) | `grayscale()` |
| S4 | Working image | 320 × 180 (factor 4 in both directions) | `DOWNSAMPLE`, `WORK_WIDTH`, `WORK_HEIGHT` |
| S5 | Block size | 8 × 8 working pixels = 32 × 32 video pixels | `BLOCK_SIZE`, `VIDEO_BLOCK_SIZE` |
| S6 | Blocks | 40 columns × 22 rows = 880, numbered left to right, then top to bottom. Working rows 176–179 have no block of their own but can be searched into | `BLOCK_COLS`, `BLOCK_ROWS` |
| S7 | Search radius | ±3 working pixels in x and y, 7 × 7 = 49 candidates | `SEARCH_RADIUS` |
| S8 | Direction | Block taken from the **older** frame, searched in the **newer** frame. Positive dx = right, positive dy = down. 1 unit = 4 video pixels | `match_block_reference()` in the testbench |
| S9 | Cost | SAD: `S(dx,dy) = Σ |older(x,y) − newer(x+dx, y+dy)|` over the 64 pixels | `update_sad_pipeline()` |
| S10 | Candidates outside the image | A candidate whose block does not fit entirely inside 320 × 180 is skipped | `inside` in `update_sad_pipeline()` |
| S11 | Winner | Lowest SAD; on a tie the earlier candidate in the search order wins (replace only if strictly smaller) | `candidate_sad < state.best_sad` |
| S12 | Second-best | Second-lowest SAD among the valid candidates, ties included (a tie gives gap 0) | `else if (candidate_sad < second_sad)` |

---

## Part 2. Different today (decide one value each)

| # | Rule | Software (`rules="ref"`) | Hardware (`block_matching.cpp`) | Trade-off |
|---|---|---|---|---|
| D1 | Downsampling | Mean of each 4 × 4 tile: `sum >> 4` | Keep the pixel at every 4th column of every 4th row | Mean averages out camera noise and is more stable; subsampling needs no adders and no line buffer. This causes most of the vector differences |
| D2 | Search order (only matters on ties) | (0,0) first, then dy −3…3, dx −3…3 | dy −3…3 (outer), dx −3…3 (inner), starting at (−3,−3) | On a tie the software stores (0,0), the hardware stores the first tied shift. Ties are never confident in either version, so only the stored, unreliable vector differs |
| D3 | Texture test | `Σ |pixel − block mean| ≥ 128`, block mean = `sum >> 6` | `brightest − darkest ≥ 16` | Max − min is cheaper but one bright pixel is enough to pass. The sum measures texture over the whole block |
| D4 | Gap test | `second − best ≥ 32` | `second − best ≥ 64` | Higher = fewer ambiguous vectors shown, but fewer vectors overall |
| D5 | Match test | `best ≤ 2000` (≈ 31 per pixel) | `best ≤ 1536` (24 per pixel) | Lower = fewer wrong vectors on occlusion and fast motion |
| D6 | Vector (0,0) | Never shown | Can be confident ("reliable stationary") | Hardware gives more information; for drawing we must decide whether stationary blocks get a dot or nothing |
| D7 | Thresholds | Arguments, change at any time | C++ constants; changing them needs a new HLS build and bitstream | AXI-Lite registers would let us tune on the board. Costs a few registers |

---

## Part 3. Interface between hardware and software (confirm)

| # | Item | Current hardware behaviour | Software needs it for |
|---|---|---|---|
| I1 | Output of the block | Video passes through unchanged. Results go to a snapshot RAM | Deciding whether the colour overlay in `of_ref.py`, `flow_lut.h` and `compare_hls.py` are still needed |
| I2 | Registers | `0x10` control (bit 0 run, bit 1 reset), `0x18` request ID, `0x20` completed ID, `0x1000` snapshot | Notebook |
| I3 | Snapshot layout | Word 0: older frame ID; word 1: newer frame ID; words 2…881: one per block. Bits 0–7 signed dx, bits 8–15 signed dy, bit 16 confident, bits 17–31 zero | `decode_snapshot()` in `of_ref.py` |
| I4 | Which frames | A request accepted at the start of frame k gives the vectors from frame k−2 to frame k−1 | Lining up software and hardware results |
| I5 | Update rate | One snapshot per request; at most one per frame | Software-vs-hardware speed comparison in the report |
| I6 | Drawing | Arrows drawn in Python from the snapshot (`Block_Matching.ipynb`) | Who owns the visualisation, and whether arrows or colours are drawn on the live video |

---

## Part 4. Optional improvements (decide yes or no)

Measured with the software model; details and data in `change_proposal.md`.

| # | Change | Effect in software tests | Hardware cost (estimate) |
|---|---|---|---|
| O1 | Subtract each block's mean before the SAD | False vectors on a brightness change: 32% → 2% (×1.2), 9% → 0% (×1.05) | Sum of every candidate block; two subtractions per pixel; one more bit |
| O2 | Do not show a vector on the rim of the search window (|dx| = 3 or |dy| = 3) | Wrong vectors on too-fast motion: 41% → 1%. Side effect: real motion of exactly 3 is hidden | Two comparators |
| O3 | Temporal check: show only if the vector changed by ≤ 1 since the previous frame | Small gain on top of O1+O2; hides vectors whose direction flips every frame | Store 880 previous vectors |
| O4 | Neighbour check: show only if ≥ 3 of 8 neighbours agree within 1 | Small gain on top of O1+O2 | Buffer a few rows of vectors |

Numbers above use the original software rules. The hardware thresholds alone already halve the false vectors in the brightness and too-fast tests (README, "Results with the hardware rules"); O1 and O2 have not been re-measured on top of them.

---

## Part 5. How to check the hardware against the software

- Compare the 880 vectors and confidence bits per frame pair, not output pictures (the block does not change the picture).
- Inputs: the same PNG frames for both. `gen_test.py` makes them; `frames.txt` works with the course streamulator.
- Hardware side: run `block_matching()` in C simulation and dump each snapshot (see `hls_check/`), or read snapshots on the board.
- Software side: `flow_between(..., rules="hls")`, or `flow_hls()` on 320 × 180 frames.
- Target: 0 differing blocks.
- Done once on 15 Dec with commit `84c863f`: 0 of 31,680 blocks differ (36 frame pairs). See README.

## Data for Part 2 (measured with the hardware rules)

`threshold_study.py` (README, "Are the hardware thresholds reasonable?"):
- D4, gap: the main trade-off. 32 / 64 / 128 gives right 47 / 38 / 25% and wrong 8.6 / 4.8 / 2.0% of Middlebury blocks. 64 is a middle choice.
- D3, contrast 16: small effect on these noise-free tests; probably protects against camera noise on flat areas.
- D5, max SAD: little effect between 1024 and 2048.
- D1, 4×4 mean with the same thresholds: slightly fewer right vectors, similar wrong ones. No reason to change unless camera noise turns out to be a problem on the board.

## Proposal

1. Confirm Part 1 and Part 3.
2. For Part 2, keep the hardware choices unless there is a reason to change; the software follows with `rules="hls"`. D1 (downsampling) and D7 (threshold registers) are worth a short discussion.
3. Decide on O2 (almost free) and O1 (most effect, real cost). O3 and O4 can wait.

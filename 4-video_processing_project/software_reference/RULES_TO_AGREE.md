# Rules to agree between software and hardware

The Python model and the HLS block must use the same rules, otherwise their vectors cannot be compared.
Left column: current `of_ref.py`. Right column: current `block_matching/block_matching.cpp` (13 Dec).

## Already the same

| Rule | Value |
|---|---|
| Pixel format | 32 bit, R = [7:0], G = [15:8], B = [23:16] |
| Grayscale | `(77R + 150G + 29B) >> 8` |
| Working image | 320 × 180 |
| Block size, search radius | 8 × 8, ±3 (49 candidates) |
| Blocks | 40 × 22 = 880; the last 4 rows have no block of their own |
| Cost | SAD; block from the older frame, searched in the newer frame |
| Direction | positive dx = right, positive dy = down; 1 unit = 4 video pixels |
| Out-of-image candidates | not considered |

## To decide

| # | Rule | Software now | Hardware now | Notes |
|---|---|---|---|---|
| 1 | Downsampling | mean of each 4×4 tile (sum >> 4) | every 4th pixel of every 4th row | Mean is less noisy; subsampling is cheaper. Biggest source of different vectors |
| 2 | Texture test | Σ\|pixel − block mean\| ≥ 128 | max − min ≥ 16 | Different measures; thresholds are not comparable |
| 3 | Gap test | second − best ≥ 32 | second − best ≥ 64 | |
| 4 | Match test | best ≤ 2000 | best ≤ 1536 | |
| 5 | Vector (0,0) | never shown | can be "confident" | Matters for drawing: show stationary dots or not |
| 6 | Candidate order on ties | (0,0) first, then raster | raster from (−3,−3) | The stored vector differs on ties; both mark ties as not confident |
| 7 | Thresholds | adjustable in Python | C++ constants (rebuild to change) | Registers would allow tuning on the board |
| 8 | Output | colour overlay on video | video unchanged; snapshot of 880 vectors, arrows drawn in Python | Decides whether `render`, `flow_lut.h` and `compare_hls.py` are needed |
| 9 | Vector encoding | — | dx bits 0–7, dy bits 8–15 (signed), confident bit 16 | Software must decode the same way |
| 10 | Which frames | pair (k−1, k) | frames k−2 → k−1, on request | Needed to line up software and hardware results |
| 11 | Optional: block-mean removal | switch, off | not implemented | Fixes brightness changes; costs hardware. See `change_proposal.md` |
| 12 | Optional: hide vectors on the search-window rim | switch, off | not implemented | Fixes most too-fast wrong vectors; almost free |
| 13 | How to compare | picture comparison (`compare_hls.py`) | own C++ reference in the testbench | Proposal: compare vectors (testbench dump or board snapshot) against `of_ref.py` |

## Proposal

- Use the hardware's choices for 1–6 and 9–10, since the HLS block already works that way. I add an "HLS rules" mode to `of_ref.py` so its vectors match the testbench exactly.
- Discuss 7, 11 and 12 (cheap improvements with data behind them).
- For 13: compare 880 vectors per frame pair, not output pictures.

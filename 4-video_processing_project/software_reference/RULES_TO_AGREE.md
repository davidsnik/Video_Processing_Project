# Rules shared by software and hardware

The Python model (`of_ref.py`) and the HLS block (`block_matching/block_matching.cpp`) must follow the same rules, otherwise their vectors cannot be compared.

**Decision on the software side (15 Dec): the software follows the hardware rules.** `of_ref.py` with `rules="hls"` copies `block_matching.cpp` (commit `84c863f`) and gives the same vectors in C simulation (0 of 31,680 blocks differ). All main results in the README use these rules. The original software rules are kept as `rules="ref"` for comparison only.

**Update 23 Dec:** the hardware (commit `417b049`, 21 Dec) now takes the three thresholds and the search radius from a register. `of_ref.py` has the same settings and still gives the same vectors in C simulation (0 differing blocks in 5 settings × 14,960 blocks, README). R6, R8, R9, I2 and Q1 below are updated.

**Still to confirm with the hardware side:** that the values below are final, plus the open decisions in Part 3. Nothing here has been discussed in a meeting yet; this list was made by reading the code.

---

## Part 1. Algorithm rules (software now matches the hardware; please confirm they are final)

| # | Rule | Value | Where in the HLS code |
|---|---|---|---|
| R1 | Pixel format | 32-bit word: R = bits [7:0], G = [15:8], B = [23:16], [31:24] unused | `block_matching.h`, `pixel_t` |
| R2 | Frame size | 1280 × 720 | `FRAME_WIDTH`, `FRAME_HEIGHT` |
| R3 | Grayscale | `Y = (77·R + 150·G + 29·B) >> 8` (integer, truncating) | `grayscale()` |
| R4 | Downsampling | Keep the pixel at every 4th column of every 4th row → 320 × 180 | `DOWNSAMPLE`, capture in `block_matching()` |
| R5 | Blocks | 8 × 8 working pixels (32 × 32 video pixels); 40 × 22 = 880, left to right, then top to bottom. Rows 176–179 have no block but can be searched into | `BLOCK_SIZE`, `BLOCK_COLS`, `BLOCK_ROWS` |
| R6 | Search | ±r working pixels in x and y, r = 3 by default (49 candidates), r = 0–3 from `config_word`. With r < 3 the hardware still steps through all 49 positions but only those inside ±r compete. Block from the **older** frame, searched in the **newer** frame. Positive dx = right, positive dy = down. 1 unit = 4 video pixels | `SEARCH_RADIUS`, `within_radius` |
| R7 | Cost | SAD over the 64 pixels. Candidates that do not fit inside 320 × 180 are skipped | `update_sad_pipeline()` |
| R8 | Search order and ties | dy −r…r (outer), dx −r…r (inner). The first lowest SAD wins; the second-lowest counts ties, so a tie gives gap 0 | `candidate_sad < state.best_sad` |
| R9 | Trusted if | brightest − darkest ≥ **16** **and** second − best ≥ **64** **and** best ≤ **1536** (64 × 24 per pixel). These are defaults; `config_word` can replace them (contrast 0–255, gap 0–16383, mean SAD 0–255). Gap 0 switches the gap test off. With a gap above 0 a block without a second candidate (r = 0) is never trusted | `DEFAULT_MIN_CONTRAST`, `DEFAULT_MIN_SAD_GAP`, `DEFAULT_MAX_MEAN_SAD`, `decode_settings()` |
| R10 | (0,0) | Can be trusted: "reliably not moving" | `confident_match()` |

What the software used before (`rules="ref"`), for the record: 4×4 mean downsampling; texture test `Σ|pixel − block mean| ≥ 128`; gap ≥ 32; best ≤ 2000; (0,0) checked first and never shown. Switching to the hardware rules shows fewer vectors but about half as many wrong ones (README).

### Are the hardware values reasonable? (`threshold_study.py`, one change at a time)

| Change | Middlebury right / wrong | Brightness test wrong | Too-fast test wrong |
|---|---|---|---|
| **Hardware values** | **38.0% / 4.8%** | **10.7%** | **19.4%** |
| gap 32 | 47.2% / 8.6% | 24.0% | 35.2% |
| gap 128 | 24.8% / 2.0% | 2.7% | 10.1% |
| contrast 8 | 39.9% / 4.8% | 11.9% | 19.4% |
| contrast 32 | 30.5% / 4.7% | 6.9% | 18.5% |
| max SAD 1024 / 2048 | 37.1% / 3.9% ; 38.1% / 5.0% | 8.0% ; 11.6% | 15.9% ; 20.5% |
| 4×4 mean instead of subsampling | 34.0% / 4.0% | 12.3% | 21.2% |

- The gap is the main setting: it trades right vectors against wrong ones. 64 is a middle choice.
- Contrast 16 changes little on these noise-free tests; on a real camera it also rejects noisy flat areas, so it is a safe value.
- Max SAD matters little between 1024 and 2048.
- 4×4 mean with the same thresholds is not better here. It might help against camera noise, which these tests cannot measure.

Conclusion: no change needed. If the demo shows too many wrong arrows, raise the gap first.

---

## Part 2. Interface between hardware and software (please confirm)

| # | Item | Current hardware behaviour | Used by |
|---|---|---|---|
| I1 | Output | Video passes through unchanged; results go to a snapshot RAM | Software no longer needs the colour overlay or `flow_lut.h` for the board |
| I2 | Registers | `0x10` control (bit 0 run, bit 1 reset, bit 2 use `config_word`), `0x18` request ID, `0x20` completed ID, `0x28` `config_word` (bits 7:0 contrast, 21:8 gap, 29:22 max mean SAD, 31:30 radius), `0x1000` snapshot. Settings are sampled at the start of a frame. With bit 2 clear the defaults apply, so nothing has to be written after loading | Notebook; `pack_settings()` in `of_ref.py` |
| I3 | Snapshot layout | Word 0: older frame ID; word 1: newer frame ID; words 2…881: one per block. Bits 0–7 signed dx, bits 8–15 signed dy, bit 16 trusted, bits 17–31 zero | `decode_snapshot()` / `encode_snapshot()` in `of_ref.py` |
| I4 | Which frames | A request accepted at the start of frame k gives the vectors from frame k−2 to frame k−1 | Lining up software and hardware results |
| I5 | Update rate | One snapshot per request, at most one per frame | Speed comparison in the report |
| I6 | Drawing | Python draws arrows from the snapshot (`Block_Matching.ipynb`): arrow = trusted motion, blue dot = trusted (0,0), grey cross = not trusted | `demo_arrows.py` draws the same way on PC |

---

## Part 3. Open decisions

| # | Question | Options | Data / cost |
|---|---|---|---|
| Q1 | **Done in `417b049`** (one packed register plus radius). Was: thresholds as constants or registers? | Keep C++ constants (any change needs a new bitstream) **or** make contrast, gap and max SAD AXI-Lite registers | Registers allow tuning on the board, especially the gap. Costs three registers |
| Q2 | O2: hide vectors on the rim of the search window (\|dx\| = 3 or \|dy\| = 3)? | yes / no | Measured on top of the hardware rules: too-fast wrong 19.4% → 0.4%; Middlebury wrong 4.8% → 1.4% (right 38.0% → 34.7%); **but real motion of exactly 3 units (12 px/frame) is hidden** (shift test right 69.9% → 34.9%). Two comparators |
| Q3 | O1: subtract each block's mean before the SAD? | yes / no | Brightness-change wrong 10.7% → 0.2%; other tests about the same. Needs the sum of every candidate block and one more bit per pixel: real hardware cost |
| Q4 | O3 temporal check, O4 neighbour check | later | Small gain on the original rules; not re-measured |
| Q5 | What does the final demo show? | Arrows from Python (current) or something drawn on the HDMI output | Affects whether any drawing hardware is needed |

Q2 and Q3 were measured with `rules="hls"` on the synthetic tests and Middlebury (details in `change_proposal.md`, earlier numbers there use the original rules).

---

## Part 4. How hardware and software are checked against each other

- Compare the 880 vectors and trusted bits per frame pair, not pictures.
- Same PNG frames for both (`gen_test.py`).
- Hardware: `hls_check/` runs `block_matching()` in C simulation and dumps every snapshot; on the board, read snapshots with the notebook.
- Software: `flow_hls()` / `analyse(..., rules="hls")`.
- Target 0 differing blocks. Done on 15 Dec with commit `84c863f`: 0 of 31,680 differ. Repeated on 23 Dec with commit `417b049` in 5 settings (default and four custom, radius 0–3): 0 of 14,960 differ in each. Re-run `hls_check/` whenever `block_matching.cpp` changes.

## Proposal

1. Confirm Part 1 (values final) and Part 2.
2. Q1: done.
3. Q2 is nearly free but hides the fastest real motion; decide after seeing the demo on the board.
4. Q3 only if brightness flicker is a visible problem in the demo.

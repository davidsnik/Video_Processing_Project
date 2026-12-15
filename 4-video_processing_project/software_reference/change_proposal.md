# Proposal to the hardware side: two small changes

> From the software part, 2026-12-12. Decision needed from you: do neither, one, or both.
> Both changes are in `of_ref.py` as **optional switches** (`zero_mean`, `edge_reject`) that are **off by default**, so the agreed rules and the current reference output are unchanged. They are turned on by default only after you agree. The comparison is in `sw\experiments.py`.

## Why

On real video the software reference does the basics well (no false vectors on a static background, whole-pixel shifts are all correct). Two weaknesses are likely to show up in a live demo:

1. **A brightness change produces false vectors.** With nothing moving and the picture 5% brighter, 9% of the blocks show a vector; at 20% brighter it is 32%. Flickering light or camera auto-exposure triggers this.
2. **Motion that is too fast produces wrong vectors.** When the true shift is outside ±3, the search can only pick the least bad position inside the window. The three existing thresholds do not stop it (40% are still shown).

## Change A: subtract the block mean before matching

**Rule** (replaces the current cost; everything else stays):

```
mp      = (sum of the 64 pixels of the block in the previous frame) >> 6
mc(u,v) = (sum of the 64 pixels of the candidate block in the current frame) >> 6
S(u,v)  = Σ | (prev(x,y) − mp) − (cur(x+u, y+v) − mc(u,v)) |
```

- Texture, the three thresholds, the tie-break rule and the out-of-bounds rule do not change.
- The largest cost is 64 × 510 = 32640, so 16 bits are still enough and `0xFFFF` still works as the invalid value.

**Hardware cost (my estimate, please judge):** each candidate block needs its 64-pixel sum before its cost can be accumulated. That means either a second pass or a sliding-window sum computed first. Two more subtractions per pixel, one more bit of width.

## Change B: do not show vectors on the rim of the search window

**Rule** (one more term in the display condition):

```
display condition, in addition:  |u| < 3  and  |v| < 3
```

- Suggested as one register bit, so it can be switched on and off.
- **Hardware cost:** two comparators and an AND gate.
- **Side effect:** true motion of exactly 3 is no longer shown. The usable range drops from 12 to 8 pixels per frame.

## Data

All thresholds are the defaults (128 / 32 / 2000); nothing was tuned on any data set. ↓ marks rows where lower is better.

| Measurement | Current | A | B | A+B |
|---|---|---|---|---|
| Whole-picture shift, vectors correct | 100% | 100% | 100% | 100% |
| Nothing moves, blocks shown ↓ | 0% | 0% | 0% | 0% |
| Brightness ×1.05, blocks shown ↓ | 9.2% | 0.0% | 7.0% | 0.0% |
| Brightness ×1.2, blocks shown ↓ | 31.7% | 2.0% | 5.8% | 1.7% |
| Brightness +20, blocks shown ↓ | 33.6% | 0.0% | 7.9% | 0.0% |
| Shift of 4 (out of range), wrong vectors shown ↓ | 40.6% | 31.8% | 0.9% | 0.7% |
| Shift of exactly 3, blocks shown | 84.4% | 84.0% | **0%** | **0%** |
| Middlebury, 6 pairs in range, error of shown blocks ↓ | 0.46 | 0.47 | 0.39 | 0.40 |
| Middlebury Urban, 2 pairs partly out of range, error of shown blocks ↓ | 2.79 | 2.95 | 1.16 | 1.33 |
| Real video stockholm, blocks clearly off the main direction ↓ | 2.7% | 2.9% | 0.3% | 0.4% |
| Real video FourPeople (static camera), blocks shown | 1.3% | 1.5% | 1.3% | 1.4% |

Errors are in pixels of the analysis image (320×180). Sources: synthetic tests use the course's `parrot.png`; Middlebury is a public data set with ground truth; the real videos are native 720p test clips from Xiph.org.

**Where it gets worse:** B drops motion of exactly 3; A is slightly worse on Urban (2.79 → 2.95); A+B is worse on Urban than B alone.

**Not tested:** the picture from the camera and HDMI capture we will actually use. The real videos above come from professional cameras with low noise and stable exposure.

## My recommendation

| Change | Recommendation | Reason |
|---|---|---|
| B | Do it, with a switch | Almost free in hardware; removes most wrong vectors from too-fast motion and repeating patterns; the switch avoids the side effect when needed |
| A | Depends on the hardware cost | Largest effect, but needs the candidate block sums. If timing or resources are tight, skip it and list brightness changes as a limitation in the report |

## What I need from you

1. A: yes or no? B: yes or no?
2. If B: which register and which bit for the switch?
3. If A is too expensive: is there a cheaper equivalent you would prefer? (I can check its effect in software first.)

After your decision I will turn the matching switches on by default, update the rule list, regenerate the reference output, and compare it with your simulation output.

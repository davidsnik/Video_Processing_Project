"""Effect of the display filters (flow_filters.py) on the hardware-rule vectors.

  python postfilter_study.py SYNTH_ROOT MB_IMAGES MB_GT [--csv out.csv]

The filters use only dx, dy and the trusted bit of every block, i.e. what a snapshot holds,
so they can run in Python on the board without changing the hardware.
  B  hide vectors on the rim of the search window (|dx| = 3 or |dy| = 3)
  N  show a block only if at least 3 of its 8 neighbours have a vector within 1
  T  show a block only if its vector is within 1 of the same block's vector one pair earlier
N and T are defined as in experiments_filters.py (fixed before looking at results).

Data and scoring are those of threshold_study.py: Middlebury (8 pairs with ground truth,
right = error <= 1 unit) and three synthetic tests made by gen_test.py from one picture:
shift_basic (motion in range), brightness (nothing moves, brightness x1.2 every other frame),
too_fast (shift of 4 units: every vector is wrong). good / wrong = % of blocks shown with a
right / wrong vector. The row "none" must equal the hardware row of threshold_study.py.
T needs an earlier pair, so its table uses only the pairs that have one.
"""
import argparse
import glob
import json
import os

import cv2
import numpy as np

from eval_middlebury import block_truth, read_flo, to_720p
from flow_filters import neighbour_ok, rim_ok, temporal_ok
from gen_test import imread_rgb
from of_ref import flow_hls, subsample, to_gray

SETS = ["middlebury", "shift_basic", "brightness", "too_fast"]


def vectors(prev_rgb, cur_rgb):
    u, v, trusted, _, _ = flow_hls(subsample(to_gray(prev_rgb)), subsample(to_gray(cur_rgb)))
    return u.astype(np.int32), v.astype(np.int32), trusted


def variants(u, v, trusted, prev):
    rim, nb = rim_ok(u, v), neighbour_ok(u, v)
    out = {"none": trusted, "B": trusted & rim, "N": trusted & nb, "B+N": trusted & rim & nb}
    if prev is not None:
        t = temporal_ok(u, v, *prev)
        out["T"] = trusted & t
        out["B+N+T"] = trusted & rim & nb & t
    return out


def load(synth_root, mb_img, mb_gt):
    sets = {}
    for name in ["shift_basic", "brightness", "too_fast"]:
        folder = os.path.join(synth_root, name)
        gt = json.load(open(os.path.join(folder, "gt.json")))
        frames = [imread_rgb(p) for p in sorted(glob.glob(os.path.join(folder, "*.png")))[:7]]
        items, prev = [], None
        for i in range(1, len(frames)):
            u, v, trusted = vectors(frames[i - 1], frames[i])
            gu, gv = gt["motion_analysis"][i - 1]
            use = np.zeros(u.shape, bool)
            use[1:-1, 1:-1] = True
            items.append((u, v, variants(u, v, trusted, prev), np.full(u.shape, float(gu)),
                          np.full(u.shape, float(gv)), use, 0.5, prev is not None))
            prev = (u, v)
        sets[name] = items
    items = []
    for flo in sorted(glob.glob(os.path.join(mb_gt, "*", "flow10.flo"))):
        d = os.path.join(mb_img, os.path.basename(os.path.dirname(flo)))

        def frame(k):
            return to_720p(imread_rgb(os.path.join(d, "frame%02d.png" % k)), cv2.INTER_LINEAR)[0]
        prev = None
        if os.path.exists(os.path.join(d, "frame09.png")):
            pu, pv, _ = vectors(frame(9), frame(10))
            prev = (pu, pv)
        u, v, trusted = vectors(frame(10), frame(11))
        gu, gv, ok, _ = block_truth(*read_flo(flo))
        ok[0, :] = ok[-1, :] = ok[:, 0] = ok[:, -1] = False
        items.append((u, v, variants(u, v, trusted, prev), gu, gv, ok, 1.0, prev is not None))
    sets["middlebury"] = items
    return sets


def score(items, name, need_prev):
    good = wrong = total = pairs = 0
    for u, v, shown, gu, gv, use, tol, has_prev in items:
        if need_prev and not has_prev:
            continue
        s = shown[name] & use
        ok = np.hypot(u - gu, v - gv) <= tol
        good += int((s & ok).sum())
        wrong += int((s & ~ok).sum())
        total += int(use.sum())
        pairs += 1
    return 100.0 * good / total, 100.0 * wrong / total, pairs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("synth_root")
    ap.add_argument("mb_images")
    ap.add_argument("mb_gt")
    ap.add_argument("--csv")
    a = ap.parse_args()
    sets = load(a.synth_root, a.mb_images, a.mb_gt)
    rows = []
    for title, names, need_prev in [("all pairs", ["none", "B", "N", "B+N"], False),
                                    ("pairs with an earlier pair", ["none", "B+N", "T", "B+N+T"], True)]:
        pairs = {s: score(sets[s], "none", need_prev)[2] for s in SETS}
        print("%s (%s)" % (title, ", ".join("%s %d" % (s, pairs[s]) for s in SETS)))
        print("%-7s | " % "filter" + " | ".join("%-11s good wrong" % s for s in SETS))
        for name in names:
            r = {"pairs": title, "filter": name}
            for s in SETS:
                r[s + "_good"], r[s + "_wrong"], r[s + "_pairs"] = score(sets[s], name, need_prev)
            rows.append(r)
            print("%-7s | " % name + " | ".join("%16.1f %5.1f" % (r[s + "_good"], r[s + "_wrong"]) for s in SETS))
        print()
    if a.csv:
        keys = list(rows[0].keys())
        with open(a.csv, "w") as f:
            f.write(",".join(keys) + "\n")
            for r in rows:
                f.write(",".join("%.2f" % r[k] if isinstance(r[k], float) else str(r[k]) for k in keys) + "\n")
        print("wrote", a.csv)


if __name__ == "__main__":
    main()

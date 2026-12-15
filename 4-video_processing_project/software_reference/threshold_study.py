"""How sensitive are the hardware (block_matching.cpp) rules to each choice?

  python threshold_study.py SYNTH_ROOT MB_IMAGES MB_GT [--csv out.csv]

Changes ONE thing at a time from the hardware defaults (contrast 16, gap 64, max SAD 1536,
every-4th-pixel downsampling) and reports, per data set:
  good   share of blocks shown with the right vector (synthetic: exact; Middlebury: error <= 1)
  wrong  share of blocks shown with a wrong vector
"Shown" includes trusted (0,0), as in the hardware.

Data sets: Middlebury (8 pairs with ground truth), and three synthetic tests made by
gen_test.py: shift_basic (all motion in range), brightness (nothing moves, brightness x1.2
every other frame: every shown non-zero vector is wrong), too_fast (shift 4: every vector wrong).

This is a sensitivity study, not a tuning run: it shows the trade-off, it does not pick numbers.
"""
import argparse
import glob
import json
import os

import cv2
import numpy as np

from eval_middlebury import block_truth, read_flo, to_720p
from gen_test import imread_rgb
from of_ref import (HLS_MAX_SAD, HLS_MIN_CONTRAST, HLS_MIN_SAD_GAP, block_flow, box_down, confident_hls,
                    contrast, hls_candidates, subsample, to_gray)

GRID = {"contrast": [0, 8, 16, 32, 48],
        "gap": [16, 32, 64, 128, 256],
        "max_sad": [768, 1024, 1536, 2048, 4096]}


def raw(prev_rgb, cur_rgb, down):
    p, c = down(to_gray(prev_rgb)), down(to_gray(cur_rgb))
    u, v, best, second = block_flow(p, c, order=hls_candidates())
    return u, v, best, second, contrast(p)


def load(synth_root, mb_img, mb_gt, down):
    """Returns {set_name: [(u, v, best, second, con, good_mask_fn_inputs)]}."""
    sets = {}
    for name in ["shift_basic", "brightness", "too_fast"]:
        folder = os.path.join(synth_root, name)
        gt = json.load(open(os.path.join(folder, "gt.json")))
        frames = [imread_rgb(p) for p in sorted(glob.glob(os.path.join(folder, "*.png")))[:7]]
        items = []
        for i in range(1, len(frames)):
            gu, gv = gt["motion_analysis"][i - 1]
            r = raw(frames[i - 1], frames[i], down)
            use = np.zeros(r[0].shape, bool)
            use[1:-1, 1:-1] = True
            items.append(r + (np.full(r[0].shape, float(gu)), np.full(r[0].shape, float(gv)), use, 0.5))
        sets[name] = items
    items = []
    for flo in sorted(glob.glob(os.path.join(mb_gt, "*", "flow10.flo"))):
        d = os.path.join(mb_img, os.path.basename(os.path.dirname(flo)))
        a, _ = to_720p(imread_rgb(os.path.join(d, "frame10.png")), cv2.INTER_LINEAR)
        c, _ = to_720p(imread_rgb(os.path.join(d, "frame11.png")), cv2.INTER_LINEAR)
        gu, gv, ok, _ = block_truth(*read_flo(flo))
        ok[0, :] = ok[-1, :] = ok[:, 0] = ok[:, -1] = False
        items.append(raw(a, c, down) + (gu, gv, ok, 1.0))
    sets["middlebury"] = items
    return sets


def score(items, con_t, gap_t, sad_t):
    good = wrong = total = 0
    for u, v, best, second, con, gu, gv, use, tol in items:
        shown = confident_hls(best, second, con, con_t, gap_t, sad_t) & use
        ok = np.hypot(u - gu, v - gv) <= tol
        good += int((shown & ok).sum())
        wrong += int((shown & ~ok).sum())
        total += int(use.sum())
    return 100.0 * good / total, 100.0 * wrong / total


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("synth_root")
    ap.add_argument("mb_images")
    ap.add_argument("mb_gt")
    ap.add_argument("--csv")
    a = ap.parse_args()
    base = {"contrast": HLS_MIN_CONTRAST, "gap": HLS_MIN_SAD_GAP, "max_sad": HLS_MAX_SAD}
    rows = []
    for down_name, down in [("subsample", subsample), ("mean4x4", box_down)]:
        sets = load(a.synth_root, a.mb_images, a.mb_gt, down)
        grid = GRID if down_name == "subsample" else {"contrast": [HLS_MIN_CONTRAST]}
        for knob, values in grid.items():
            for val in values:
                t = dict(base, **{knob: val})
                r = {"down": down_name, "knob": knob, "value": val}
                for s, items in sets.items():
                    r[s + "_good"], r[s + "_wrong"] = score(items, t["contrast"], t["gap"], t["max_sad"])
                rows.append(r)
    names = ["middlebury", "shift_basic", "brightness", "too_fast"]
    print("%-10s %-9s %6s | " % ("down", "changed", "value") +
          " | ".join("%-11s good wrong" % n for n in names))
    for r in rows:
        mark = " *" if r["down"] == "subsample" and r["value"] == base[r["knob"]] else "  "
        print("%-10s %-9s %6d%s| " % (r["down"], r["knob"], r["value"], mark) +
              " | ".join("%16.1f %5.1f" % (r[n + "_good"], r[n + "_wrong"]) for n in names))
    print("* = hardware default. good/wrong = % of blocks shown with a right/wrong vector.")
    if a.csv:
        keys = list(rows[0].keys())
        with open(a.csv, "w") as f:
            f.write(",".join(keys) + "\n")
            for r in rows:
                f.write(",".join(str(round(r[k], 2)) if isinstance(r[k], float) else str(r[k]) for k in keys) + "\n")
        print("saved:", a.csv)


if __name__ == "__main__":
    main()

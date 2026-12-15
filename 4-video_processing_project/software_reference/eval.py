"""Accuracy evaluation on the synthetic tests made by gen_test.py.

  python eval.py SYNTH_ROOT                 table on the console
  python eval.py SYNTH_ROOT --csv acc.csv   also save the table
  python eval.py SYNTH_ROOT --t-amb 64      other thresholds (--t-tex, --t-max)
  python eval.py --selftest                 check the metric code itself

Columns (all in ANALYSIS pixels; multiply by 4 for original pixels):
  blocks      number of blocks compared (outermost ring of blocks is left out)
  epe_all     mean endpoint error over all compared blocks
  epe_shown   mean endpoint error over blocks that pass the thresholds
  correct     share of blocks whose vector is the nearest integer to the truth
  shown       share of blocks that pass the thresholds
For tests whose true motion is (0,0), "shown" is the false-alarm rate.
"""
import argparse
import csv
import glob
import json
import os
import sys

import numpy as np

from gen_test import imread_rgb
from of_ref import B, DS, box_down, block_flow, confident, texture, to_gray

K = DS * B        # one block covers K x K original pixels


def metrics(u, v, valid, gt_u, gt_v, use):
    """u, v, valid: per-block results. gt_u, gt_v: true motion per block. use: blocks to count."""
    eu = u.astype(np.float64) - gt_u
    ev = v.astype(np.float64) - gt_v
    err = np.hypot(eu, ev)
    correct = (np.abs(eu) <= 0.5) & (np.abs(ev) <= 0.5)
    shown = valid & use
    return {"blocks": int(use.sum()),
            "epe_all": float(err[use].mean()) if use.any() else float("nan"),
            "epe_shown": float(err[shown].mean()) if shown.any() else float("nan"),
            "correct": float(correct[use].mean()) if use.any() else float("nan"),
            "shown": float(valid[use].mean()) if use.any() else float("nan")}


def average(rows):
    """Average per-pair metrics; nan entries (nothing shown) are skipped."""
    out = {}
    for k in rows[0]:
        vals = [r[k] for r in rows if not np.isnan(r[k])]
        out[k] = float(np.mean(vals)) if vals else float("nan")
    out["blocks"] = int(round(out["blocks"]))
    return out


def box_masks(gt, i, shape):
    """Blocks fully inside the moving patch in the previous frame / fully outside it in both frames."""
    x0, y0, w, h = gt["box_px"]
    sx, sy = gt["step_px"]
    by, bx = np.mgrid[0:shape[0], 0:shape[1]]
    left, top = bx * K, by * K

    def inside(px, py):
        return (left >= px) & (left + K <= px + w) & (top >= py) & (top + K <= py + h)

    def outside(px, py):
        return (left + K <= px) | (left >= px + w) | (top + K <= py) | (top >= py + h)

    p = (x0 + (i - 1) * sx, y0 + (i - 1) * sy)      # patch position in the previous frame
    c = (x0 + i * sx, y0 + i * sy)                  # ... and in the current frame
    return inside(*p), outside(*p) & outside(*c)


def eval_folder(folder, th):
    """Returns a list of (row_name, metrics) for one test folder."""
    gt = json.load(open(os.path.join(folder, "gt.json")))
    paths = sorted(glob.glob(os.path.join(folder, "*.png")))
    small = [box_down(to_gray(imread_rgb(p))) for p in paths]
    name = os.path.basename(os.path.normpath(folder))
    per = {}
    for i in range(1, len(small)):
        u, v, best, second = block_flow(small[i - 1], small[i])
        valid = confident(u, v, best, second, texture(small[i - 1]), **th)
        inner = np.zeros(u.shape, bool)
        inner[1:-1, 1:-1] = True
        if gt["type"] == "global":
            gu, gv = gt["motion_analysis"][i - 1]
            per.setdefault(name, []).append(metrics(u, v, valid, gu, gv, inner))
        else:
            ins, outs = box_masks(gt, i, u.shape)
            gu, gv = gt["motion_analysis_inside"]
            per.setdefault(name + "_inside", []).append(metrics(u, v, valid, gu, gv, ins & inner))
            per.setdefault(name + "_outside", []).append(metrics(u, v, valid, 0.0, 0.0, outs & inner))
    return [(k, average(r)) for k, r in per.items()]


def fmt(x, pct=False):
    if isinstance(x, float) and np.isnan(x):
        return "-"
    return "%.1f%%" % (100 * x) if pct else "%.3f" % x


def selftest():
    u = np.array([[2, 2], [0, -3]], np.int8)
    v = np.array([[-1, 0], [0, 1]], np.int8)
    allb = np.ones((2, 2), bool)
    m = metrics(u, v, allb, u, v, allb)
    assert m["epe_all"] == 0 and m["correct"] == 1
    m = metrics(u, v, allb, u + 1.0, v, allb)                 # truth off by one in u
    assert m["epe_all"] == 1 and m["correct"] == 0
    m = metrics(u, v, np.array([[True, False], [False, False]]), 2.0, 0.0, allb)
    assert abs(m["epe_shown"] - 1.0) < 1e-12 and m["shown"] == 0.25
    m = metrics(u, v, np.zeros((2, 2), bool), 0.0, 0.0, allb)
    assert np.isnan(m["epe_shown"])
    print("selftest passed")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("synth_root", nargs="?")
    ap.add_argument("--csv")
    ap.add_argument("--t-tex", type=int, default=128)
    ap.add_argument("--t-amb", type=int, default=32)
    ap.add_argument("--t-max", type=int, default=2000)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    if not a.synth_root:
        ap.error("give SYNTH_ROOT or --selftest")
    th = {"t_tex": a.t_tex, "t_amb": a.t_amb, "t_max": a.t_max}
    rows = []
    for folder in sorted(glob.glob(os.path.join(a.synth_root, "*", ""))):
        if os.path.exists(os.path.join(folder, "gt.json")):
            rows += eval_folder(folder, th)
    if not rows:
        sys.exit("no test folders with gt.json under %s" % a.synth_root)
    print("thresholds:", th)
    print("%-16s %7s %9s %10s %9s %8s" % ("test", "blocks", "epe_all", "epe_shown", "correct", "shown"))
    for name, m in rows:
        print("%-16s %7d %9s %10s %9s %8s" % (name, m["blocks"], fmt(m["epe_all"]), fmt(m["epe_shown"]),
                                              fmt(m["correct"], True), fmt(m["shown"], True)))
    if a.csv:
        with open(a.csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["test", "blocks", "epe_all", "epe_shown", "correct", "shown", "t_tex", "t_amb", "t_max"])
            for name, m in rows:
                w.writerow([name, m["blocks"], m["epe_all"], m["epe_shown"], m["correct"], m["shown"],
                            a.t_tex, a.t_amb, a.t_max])
        print("saved:", a.csv)


if __name__ == "__main__":
    main()

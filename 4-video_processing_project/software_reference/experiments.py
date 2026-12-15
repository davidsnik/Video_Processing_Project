"""Trial variants of the matcher. NOT part of the agreed reference (of_ref.py stays as it is).

  python experiments.py --synth SYNTH_ROOT --mb-images OTHER_DATA --mb-gt OTHER_GT_FLOW --real REAL_ROOT

Variants, all with the default thresholds (nothing is tuned per data set):
  base      of_ref.py as agreed
  zsad      each block has its own mean subtracted before the SAD (against brightness changes)
  edge      a vector on the rim of the search window (|u| = 3 or |v| = 3) is not shown
            (against motion that is faster than the search range)
  zsad+edge both
Every number is reported for every variant, also where a variant makes things worse.
"""
import argparse
import glob
import json
import os

import cv2
import numpy as np

from eval_middlebury import block_truth, read_flo, to_720p
from gen_test import imread_rgb
from of_ref import B, INVALID, R, box_down, candidates, confident, texture, to_gray

VARIANTS = ["base", "zsad", "edge", "zsad+edge"]


def block_flow_x(prev, cur, zero_mean, b=B, r=R):
    """Same as of_ref.block_flow; with zero_mean each block has its mean (sum >> 6) removed first."""
    h, w = prev.shape
    nby, nbx = h // b, w // b
    shift = int(np.log2(b * b))
    p = prev[:nby * b, :nbx * b].astype(np.int32)
    if zero_mean:
        pm = p.reshape(nby, b, nbx, b).sum(axis=(1, 3)) >> shift
        p = p - np.repeat(np.repeat(pm, b, axis=0), b, axis=1)
    pad = np.zeros((h + 2 * r, w + 2 * r), np.int32)
    pad[r:r + h, r:r + w] = cur
    y0 = np.arange(nby)[:, None] * b
    x0 = np.arange(nbx)[None, :] * b
    cand = candidates(r)
    costs = np.empty((len(cand), nby, nbx), np.uint16)
    for i, (u, v) in enumerate(cand):
        c = pad[r + v:r + v + nby * b, r + u:r + u + nbx * b]
        if zero_mean:
            cm = c.reshape(nby, b, nbx, b).sum(axis=(1, 3)) >> shift
            c = c - np.repeat(np.repeat(cm, b, axis=0), b, axis=1)
        sad = np.abs(p - c).reshape(nby, b, nbx, b).sum(axis=(1, 3))
        ok = (x0 + u >= 0) & (x0 + b - 1 + u < w) & (y0 + v >= 0) & (y0 + b - 1 + v < h)
        costs[i] = np.where(ok, sad, INVALID)
    idx = costs.argmin(axis=0)
    cu = np.array([c[0] for c in cand], np.int8)
    cv_ = np.array([c[1] for c in cand], np.int8)
    return cu[idx], cv_[idx], costs.min(axis=0), np.partition(costs, 1, axis=0)[1]


def flow(prev, cur, variant):
    """prev, cur: 320x180 grey. Returns u, v, shown."""
    u, v, best, second = block_flow_x(prev, cur, "zsad" in variant)
    shown = confident(u, v, best, second, texture(prev))
    if "edge" in variant:
        shown &= (np.abs(u) < R) & (np.abs(v) < R)
    return u, v, shown


def small(rgb):
    return box_down(to_gray(rgb))


def load_small(folder):
    return [small(imread_rgb(p)) for p in sorted(glob.glob(os.path.join(folder, "*.png")))]


INNER = (slice(1, -1), slice(1, -1))


def synth_rows(root):
    rows = []
    seq = {n: load_small(os.path.join(root, n)) for n in ["shift_basic", "static", "too_fast", "brightness", "box"]}
    gt = json.load(open(os.path.join(root, "shift_basic", "gt.json")))["motion_analysis"]
    base_rgb = imread_rgb(os.path.join(root, "static", "f000.png"))
    gains = {g: small(np.clip(base_rgb.astype(np.float32) * g, 0, 255).astype(np.uint8)) for g in (1.05, 1.2)}
    offs = small(np.clip(base_rgb.astype(np.int16) + 20, 0, 255).astype(np.uint8))

    def per_variant(fn):
        return [fn(v) for v in VARIANTS]

    def shift_stats(var, what):
        s = seq["shift_basic"]
        hit, shown, rim = [], [], []
        for i in range(1, len(s)):
            u, v, sh = flow(s[i - 1], s[i], var)
            ok = (u[INNER] == gt[i - 1][0]) & (v[INNER] == gt[i - 1][1])
            hit.append(ok.mean())
            (rim if max(abs(gt[i - 1][0]), abs(gt[i - 1][1])) == R else shown).append(sh[INNER].mean())
        return {"hit": np.mean(hit), "shown": np.mean(shown), "rim": np.mean(rim)}[what]

    def shown_frac(a, b, var):
        return flow(a, b, var)[2][INNER].mean()

    def seq_shown(name, var):
        s = seq[name]
        return np.mean([shown_frac(s[i - 1], s[i], var) for i in range(1, len(s))])

    st = seq["static"][0]
    rows.append(("synthetic: whole-picture shift, vectors correct", "%", per_variant(lambda v: shift_stats(v, "hit")), "high"))
    rows.append(("synthetic: shift up to 2, blocks shown", "%", per_variant(lambda v: shift_stats(v, "shown")), "high"))
    rows.append(("synthetic: shift of exactly 3, blocks shown", "%", per_variant(lambda v: shift_stats(v, "rim")), "high"))
    rows.append(("synthetic: nothing moves, blocks shown", "%", per_variant(lambda v: seq_shown("static", v)), "0"))
    rows.append(("synthetic: brightness x1.05, blocks shown", "%", per_variant(lambda v: shown_frac(st, gains[1.05], v)), "0"))
    rows.append(("synthetic: brightness x1.2, blocks shown", "%", per_variant(lambda v: shown_frac(st, gains[1.2], v)), "0"))
    rows.append(("synthetic: brightness +20, blocks shown", "%", per_variant(lambda v: shown_frac(st, offs, v)), "0"))
    rows.append(("synthetic: too fast (4), blocks shown (all wrong)", "%", per_variant(lambda v: seq_shown("too_fast", v)), "0"))
    return rows


def middlebury_rows(img_root, gt_root):
    res = {}
    for flo in sorted(glob.glob(os.path.join(gt_root, "*", "flow10.flo"))):
        name = os.path.basename(os.path.dirname(flo))
        a, _ = to_720p(imread_rgb(os.path.join(img_root, name, "frame10.png")), cv2.INTER_LINEAR)
        c, _ = to_720p(imread_rgb(os.path.join(img_root, name, "frame11.png")), cv2.INTER_LINEAR)
        gu, gv, ok, _ = block_truth(*read_flo(flo))
        ok[0, :] = ok[-1, :] = False
        ok[:, 0] = ok[:, -1] = False
        pa, pc = small(a), small(c)
        for var in VARIANTS:
            u, v, sh = flow(pa, pc, var)
            err = np.hypot(u - gu, v - gv)
            m = ok & sh
            res[(name, var)] = (err[m].mean() if m.any() else np.nan, sh[ok].mean(), (err[m] > 1.5).mean() if m.any() else np.nan)
    names = sorted({k[0] for k in res})
    slow = [n for n in names if not n.startswith("Urban")]
    fast = [n for n in names if n.startswith("Urban")]
    rows = []
    for label, group in [("Middlebury, motion in range (%d pairs)" % len(slow), slow),
                         ("Middlebury, Urban, motion partly too fast (%d pairs)" % len(fast), fast)]:
        rows.append((label + ": error of shown blocks", "px", [np.nanmean([res[(n, v)][0] for n in group]) for v in VARIANTS], "low"))
        rows.append((label + ": shown blocks off by more than 1.5", "%", [np.nanmean([res[(n, v)][2] for n in group]) for v in VARIANTS], "low"))
        rows.append((label + ": blocks shown", "%", [np.mean([res[(n, v)][1] for n in group]) for v in VARIANTS], "-"))
    return rows


def real_rows(root):
    rows = []
    for d in sorted(glob.glob(os.path.join(root, "*", ""))):
        name = os.path.basename(os.path.normpath(d))
        s = load_small(d)
        shown, odd = {v: [] for v in VARIANTS}, {v: [] for v in VARIANTS}
        for i in range(1, len(s)):
            for var in VARIANTS:
                u, v, sh = flow(s[i - 1], s[i], var)
                shown[var].append(sh.mean())
                if sh.sum() >= 20:      # share of shown vectors more than 1 away from the most common one
                    vec = np.stack([u[sh], v[sh]], 1).astype(np.int32)
                    uniq, n = np.unique(vec, axis=0, return_counts=True)
                    top = uniq[n.argmax()]
                    odd[var].append((np.abs(vec - top).max(axis=1) > 1).mean())
        rows.append(("real 720p video %s: blocks shown" % name, "%", [np.mean(shown[v]) for v in VARIANTS], "-"))
        if all(odd[v] for v in VARIANTS):
            rows.append(("real 720p video %s: shown vectors far from the main one" % name, "%",
                         [np.mean(odd[v]) for v in VARIANTS], "see text"))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synth")
    ap.add_argument("--mb-images")
    ap.add_argument("--mb-gt")
    ap.add_argument("--real")
    ap.add_argument("--csv")
    a = ap.parse_args()
    rows = []
    if a.synth:
        rows += synth_rows(a.synth)
    if a.mb_images and a.mb_gt:
        rows += middlebury_rows(a.mb_images, a.mb_gt)
    if a.real:
        rows += real_rows(a.real)
    print("%-66s %4s %9s %9s %9s %10s  %s" % ("measurement", "unit", *VARIANTS, "want"))
    for label, unit, vals, want in rows:
        cells = ["%8.1f%%" % (100 * x) if unit == "%" else "%9.2f" % x for x in vals]
        print("%-66s %4s %s %s %s  %s  %s" % (label, unit, cells[0], cells[1], cells[2], cells[3].rjust(10), want))
    if a.csv:
        with open(a.csv, "w") as f:
            f.write("measurement,unit," + ",".join(VARIANTS) + ",want\n")
            for label, unit, vals, want in rows:
                f.write("%s,%s,%s,%s\n" % (label.replace(",", ";"), unit, ",".join("%.4f" % x for x in vals), want))
        print("saved:", a.csv)


if __name__ == "__main__":
    main()

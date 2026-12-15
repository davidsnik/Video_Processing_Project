"""Trial of two display filters on top of the matcher. NOT part of the agreed reference.

  python experiments_filters.py --image PHOTO --mb-images OTHER_DATA --mb-gt OTHER_GT_FLOW --real REAL_ROOT

Filters (both fixed before looking at any result; nothing is tuned per data set):
  T  temporal:  a block is shown only if its vector differs by at most 1 (in u and in v)
                from the vector the same block had one frame earlier
  N  neighbour: a block is shown only if at least 3 of its 8 neighbours have a vector
                that differs by at most 1 (in u and in v)
Both use the raw vectors, also of blocks that are not shown.
A = block mean removed before matching, B = vectors on the rim of the search window not shown.
Every pair needs one earlier pair for T, so the first pair of each sequence is not counted.
"""
import argparse
import glob
import os

import cv2
import numpy as np

from eval_middlebury import block_truth, read_flo, to_720p
from gen_test import crop, imread_rgb, load_big
from of_ref import box_down, block_flow, confident, texture, to_gray

#            name        A      B      T      N
VARIANTS = [("base",    False, False, False, False),
            ("A+B",     True,  True,  False, False),
            ("A+B+T",   True,  True,  True,  False),
            ("A+B+N",   True,  True,  False, True),
            ("A+B+T+N", True,  True,  True,  True),
            ("B+T+N",   False, True,  True,  True)]
NAMES = [v[0] for v in VARIANTS]
N_MIN = 3


def small(rgb):
    return box_down(to_gray(rgb))


def neighbour_ok(u, v):
    u, v = u.astype(np.int32), v.astype(np.int32)
    pu = np.pad(u, 1, constant_values=99)
    pv = np.pad(v, 1, constant_values=99)
    h, w = u.shape
    n = np.zeros(u.shape, np.int32)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dy or dx:
                n += ((np.abs(pu[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] - u) <= 1)
                      & (np.abs(pv[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] - v) <= 1))
    return n >= N_MIN


def run(seq):
    """seq: list of 320x180 grey frames. Returns {variant: [(u, v, shown) for pairs 2..]}."""
    out = {}
    raw = {}
    for zm in (False, True):
        raw[zm] = []
        for i in range(1, len(seq)):
            u, v, best, second = block_flow(seq[i - 1], seq[i], zero_mean=zm)
            tex = texture(seq[i - 1])
            raw[zm].append((u, v, best, second, tex))
    for name, a, b, t, n in VARIANTS:
        res = []
        for i in range(1, len(raw[a])):
            u, v, best, second, tex = raw[a][i]
            shown = confident(u, v, best, second, tex, edge_reject=b)
            if t:
                pu, pv = raw[a][i - 1][0], raw[a][i - 1][1]
                shown &= (np.abs(u.astype(np.int32) - pu) <= 1) & (np.abs(v.astype(np.int32) - pv) <= 1)
            if n:
                shown &= neighbour_ok(u, v)
            res.append((u, v, shown))
        out[name] = res
    return out


INNER = (slice(1, -1), slice(1, -1))


def synthetic_rows(image):
    big = load_big(image)
    base = crop(big, 0, 0)
    rows = []

    def add(label, want, fn, seq_rgb, pairs=None):
        res = run([small(f) for f in seq_rgb])
        vals = []
        for name in NAMES:
            r = res[name] if pairs is None else [res[name][p] for p in pairs]
            vals.append(np.mean([fn(u, v, s) for u, v, s in r]))
        rows.append((label, "%", vals, want))

    shown = lambda u, v, s: s[INNER].mean()
    # constant in-range motion of the whole picture: (8, -4) px per frame = (2, -1)
    seq = [crop(big, 8 * i, -4 * i) for i in range(6)]
    add("synthetic: steady shift (2,-1), correct and shown", "high",
        lambda u, v, s: ((u == 2) & (v == -1) & s)[INNER].mean(), seq)
    # the motion changes every frame: (2,-1) then (-2,1) then (2,-1) ...
    seq = [crop(big, 8 * (i % 2), -4 * (i % 2)) for i in range(6)]
    add("synthetic: direction flips every frame, blocks shown", "high", shown, seq)
    add("synthetic: nothing moves, blocks shown", "0", shown, [base] * 5)
    g = lambda k: np.clip(base.astype(np.float32) * k, 0, 255).astype(np.uint8)
    add("synthetic: one brightness step x1.05, blocks shown", "0", shown, [base, base, base, g(1.05), g(1.05)], pairs=[1])
    add("synthetic: one brightness step x1.2, blocks shown", "0", shown, [base, base, base, g(1.2), g(1.2)], pairs=[1])
    add("synthetic: brightness flickers x1.2 every frame, blocks shown", "0", shown, [base, g(1.2)] * 3)
    seq = [crop(big, 16 * i, 0) for i in range(5)]
    add("synthetic: steady shift of 4 (too fast), blocks shown (all wrong)", "0", shown, seq)
    # small moving object: 128x128 patch, 8 px per frame, on a static background
    patch = load_big(None)[:128, :128]
    seq, ins, outs = [], None, None
    for i in range(6):
        f = base.copy()
        f[256:384, 320 + 8 * i:448 + 8 * i] = patch
        seq.append(f)

    def box_in(u, v, s):          # blocks (rows 8..11, cols 11..13) are inside the patch for all frames
        return ((u == 2) & (v == 0) & s)[8:12, 11:14].mean()

    def box_out(u, v, s):
        m = np.ones(s.shape, bool)
        m[7:13, 9:17] = False
        m[0, :] = m[-1, :] = False
        m[:, 0] = m[:, -1] = False
        return s[m].mean()

    add("synthetic: small moving patch, inside correct and shown", "high", box_in, seq)
    add("synthetic: small moving patch, background blocks shown", "0", box_out, seq)
    return rows


def middlebury_rows(img_root, gt_root):
    per = {}
    for flo in sorted(glob.glob(os.path.join(gt_root, "*", "flow10.flo"))):
        name = os.path.basename(os.path.dirname(flo))
        f9 = os.path.join(img_root, name, "frame09.png")
        if not os.path.exists(f9):
            continue                                  # no earlier frame -> T cannot be applied
        seq = [small(to_720p(imread_rgb(os.path.join(img_root, name, "frame%02d.png" % k)), cv2.INTER_LINEAR)[0])
               for k in (9, 10, 11)]
        gu, gv, ok, _ = block_truth(*read_flo(flo))
        ok[0, :] = ok[-1, :] = False
        ok[:, 0] = ok[:, -1] = False
        res = run(seq)
        for var in NAMES:
            u, v, sh = res[var][0]
            err = np.hypot(u - gu, v - gv)
            m = ok & sh
            per[(name, var)] = (err[m].mean() if m.any() else np.nan, sh[ok].mean(),
                                (err[m] > 1.5).mean() if m.any() else np.nan)
    names = sorted({k[0] for k in per})
    rows = []
    for label, group in [("Middlebury in range (%s)" % ", ".join(n for n in names if not n.startswith("Urban")),
                          [n for n in names if not n.startswith("Urban")]),
                         ("Middlebury Urban (partly too fast)", [n for n in names if n.startswith("Urban")])]:
        rows.append((label + ": error of shown blocks", "px", [np.nanmean([per[(n, v)][0] for n in group]) for v in NAMES], "low"))
        rows.append((label + ": shown blocks off by more than 1.5", "%", [np.nanmean([per[(n, v)][2] for n in group]) for v in NAMES], "low"))
        rows.append((label + ": blocks shown", "%", [np.mean([per[(n, v)][1] for n in group]) for v in NAMES], "-"))
    return rows


def real_rows(root):
    rows = []
    for d in sorted(glob.glob(os.path.join(root, "*", ""))):
        name = os.path.basename(os.path.normpath(d))
        res = run([small(imread_rgb(p)) for p in sorted(glob.glob(os.path.join(d, "*.png")))])
        shown, odd = [], []
        for var in NAMES:
            shown.append(np.mean([s.mean() for _, _, s in res[var]]))
            o = []
            for u, v, s in res[var]:
                if s.sum() >= 20:
                    vec = np.stack([u[s], v[s]], 1).astype(np.int32)
                    uniq, n = np.unique(vec, axis=0, return_counts=True)
                    o.append((np.abs(vec - uniq[n.argmax()]).max(axis=1) > 1).mean())
            odd.append(np.mean(o) if o else np.nan)
        rows.append(("real 720p %s: blocks shown" % name, "%", shown, "-"))
        if not np.isnan(odd).any():
            rows.append(("real 720p %s: shown vectors far from the main one" % name, "%", odd, "see text"))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--image", help="photo for the synthetic tests")
    ap.add_argument("--mb-images")
    ap.add_argument("--mb-gt")
    ap.add_argument("--real")
    ap.add_argument("--csv")
    a = ap.parse_args()
    rows = []
    if a.image:
        rows += synthetic_rows(a.image)
    if a.mb_images and a.mb_gt:
        rows += middlebury_rows(a.mb_images, a.mb_gt)
    if a.real:
        rows += real_rows(a.real)
    print("%-68s %4s " % ("measurement", "unit") + " ".join("%8s" % n for n in NAMES) + "  want")
    for label, unit, vals, want in rows:
        cells = ["%7.1f%%" % (100 * x) if unit == "%" else "%8.2f" % x for x in vals]
        print("%-68s %4s " % (label[:68], unit) + " ".join(cells) + "  " + want)
    if a.csv:
        with open(a.csv, "w") as f:
            f.write("measurement,unit," + ",".join(NAMES) + ",want\n")
            for label, unit, vals, want in rows:
                f.write("%s,%s,%s,%s\n" % (label.replace(",", ";"), unit, ",".join("%.4f" % x for x in vals), want))
        print("saved:", a.csv)


if __name__ == "__main__":
    main()

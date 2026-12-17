"""Which hardware changes would actually improve the result? Accuracy study in software.

  python experiments_performance.py PARROT_PNG MB_IMAGES MB_GT [--csv out.csv]

Starts from the hardware rules (block_matching.cpp: every 4th pixel, 8x8 blocks, +-3,
contrast 16 / gap 64 / max SAD 1536, raster candidate order) and changes ONE design choice:

  bits4, bits6   store gray pixels with fewer bits (thresholds scaled with the pixel range)
  r5, r7         larger search radius (needs more parallel SAD hardware to fit in a frame)
  pyramid        coarse search +-3 on a 1/8 image, then +-1 around it on the 1/4 image
  mean4x4        4x4 average instead of every 4th pixel (anti-noise)
  ds2_bits4      every 2nd pixel (finer 16x16-pixel blocks), 4-bit pixels to fit in memory

Data:
  synthetic   parrot picture shifted by 0..24 video px per frame (exact truth), plus the same
              with camera-like noise (Gaussian, sigma 4 per pixel, new every frame), and a
              brightness change x1.2 with no motion
  middlebury  8 pairs with ground-truth flow (scaled to 720p)

Correct = within 2 video px of the truth (synthetic) or 4 video px (Middlebury), so different
downsampling factors are compared in the same unit. "right"/"wrong" = % of blocks shown
(trusted) with a right/wrong vector. Hardware columns are rough estimates (see est_cost()).
This is a study of directions, not a tuning run.
"""
import argparse
import glob
import os

import cv2
import numpy as np

from eval_middlebury import UNKNOWN, read_flo, to_720p
from gen_test import crop, load_big
from of_ref import INVALID, box_down, to_gray

B = 8
FRAME_STEPS = 1280 * 720 - 1          # steps available per frame (one per pixel)


def prep(rgb, ds, mode="sub", bits=8):
    g = to_gray(rgb)
    if mode == "mean":
        s = box_down(g, ds) if ds == 4 else g.reshape(720 // ds, ds, 1280 // ds, ds).mean(axis=(1, 3)).astype(np.uint8)
    else:
        s = g[::ds, ::ds]
    return np.ascontiguousarray(s >> (8 - bits)).astype(np.int16)


def raster(r):
    return [(u, v) for v in range(-r, r + 1) for u in range(-r, r + 1)]


def cost_volume(p, c, r):
    h, w = p.shape
    nby, nbx = h // B, w // B
    pp = p[:nby * B, :nbx * B]
    pad = np.zeros((h + 2 * r, w + 2 * r), np.int16)
    pad[r:r + h, r:r + w] = c
    y0 = np.arange(nby)[:, None] * B
    x0 = np.arange(nbx)[None, :] * B
    cand = raster(r)
    costs = np.empty((len(cand), nby, nbx), np.int32)
    for i, (u, v) in enumerate(cand):
        cc = pad[r + v:r + v + nby * B, r + u:r + u + nbx * B]
        sad = np.abs(pp - cc).reshape(nby, B, nbx, B).sum(axis=(1, 3))
        ok = (x0 + u >= 0) & (x0 + B - 1 + u < w) & (y0 + v >= 0) & (y0 + B - 1 + v < h)
        costs[i] = np.where(ok, sad, INVALID)
    return cand, costs


def decide(cand, costs, p, bits):
    nby, nbx = costs.shape[1:]
    idx = costs.argmin(axis=0)
    best = costs.min(axis=0)
    second = np.partition(costs, 1, axis=0)[1]
    blk = p[:nby * B, :nbx * B].reshape(nby, B, nbx, B)
    con = blk.max(axis=(1, 3)) - blk.min(axis=(1, 3))
    sh = 8 - bits
    trusted = (con >= max(16 >> sh, 1)) & (second - best >= max(64 >> sh, 1)) & (best <= (1536 >> sh))
    cu = np.array([q[0] for q in cand])
    cv = np.array([q[1] for q in cand])
    return cu[idx], cv[idx], trusted


def flow(variant, a, b):
    """Returns u, v in VIDEO pixels per block, trusted mask, block size in video px."""
    ds, mode, bits, r = variant["ds"], variant.get("mode", "sub"), variant.get("bits", 8), variant.get("r", 3)
    p, c = prep(a, ds, mode, bits), prep(b, ds, mode, bits)
    if variant.get("pyramid"):
        pc, cc = prep(a, 8, mode, bits), prep(b, 8, mode, bits)
        uc, vc, _ = decide(*cost_volume(pc, cc, 3), pc, bits)
        cand, costs = cost_volume(p, c, 7)
        nby, nbx = costs.shape[1:]
        pu = 2 * np.repeat(np.repeat(uc, 2, 0), 2, 1)[:nby, :nbx]
        pv = 2 * np.repeat(np.repeat(vc, 2, 0), 2, 1)[:nby, :nbx]
        for i, (u, v) in enumerate(cand):
            far = (np.abs(u - pu) > 1) | (np.abs(v - pv) > 1)
            costs[i][far] = INVALID
        u, v, t = decide(cand, costs, p, bits)
    else:
        u, v, t = decide(*cost_volume(p, c, r), p, bits)
    return u * ds, v * ds, t, ds * B


def est_cost(variant):
    """Rough per-frame step count (sequential rows: current design; parallel: all dx of a row at once)
    and frame memory for three banks. Estimates only, not synthesized."""
    ds, bits, r = variant["ds"], variant.get("bits", 8), variant.get("r", 3)
    nblk = (1280 // ds // B) * (720 // ds // B)
    if variant.get("pyramid"):
        coarse = 220 * (64 + 196 + 49 * B + 25)
        fine = 880 * (64 + 100 + 9 * B + 25)
        seq = coarse + fine
        par = 220 * (64 + 196 + 7 * B + 25) + 880 * (64 + 100 + 3 * B + 25)
        mem = 3 * (320 * 180 + 160 * 90) * bits / 8
    else:
        load = B * B + (B + 2 * r) ** 2
        seq = nblk * (load + (2 * r + 1) ** 2 * B + 25)
        par = nblk * (load + (2 * r + 1) * B + 25)
        mem = 3 * (1280 // ds) * (720 // ds) * bits / 8
    return 100.0 * seq / FRAME_STEPS, 100.0 * par / FRAME_STEPS, mem / 1000.0


def synth_pairs(parrot):
    big = load_big(parrot)
    rng = np.random.default_rng(1)
    shifts = [(0, 0), (4, 0), (8, 4), (12, -8), (16, 0), (20, 12), (24, -16), (0, 20)]
    clean, noisy = [], []
    for dx, dy in shifts:
        a, b = crop(big, 0, 0), crop(big, dx, dy)
        clean.append((a, b, dx, dy))
        na = np.clip(a + rng.normal(0, 4, a.shape), 0, 255).astype(np.uint8)
        nb = np.clip(b + rng.normal(0, 4, b.shape), 0, 255).astype(np.uint8)
        noisy.append((na, nb, dx, dy))
    a = crop(big, 0, 0)
    bright = [(a, np.clip(a.astype(np.float32) * 1.2, 0, 255).astype(np.uint8), 0, 0)]
    return {"synthetic": clean, "noisy": noisy, "brightness": bright}


def mb_pairs(mb_img, mb_gt):
    out = []
    for flo in sorted(glob.glob(os.path.join(mb_gt, "*", "flow10.flo"))):
        d = os.path.join(mb_img, os.path.basename(os.path.dirname(flo)))
        from gen_test import imread_rgb
        a, _ = to_720p(imread_rgb(os.path.join(d, "frame10.png")), cv2.INTER_LINEAR)
        b, _ = to_720p(imread_rgb(os.path.join(d, "frame11.png")), cv2.INTER_LINEAR)
        gu, gv = read_flo(flo)
        known = ((np.abs(gu) < UNKNOWN) & (np.abs(gv) < UNKNOWN)).astype(np.float32)
        gu7, s = to_720p(np.where(known > 0, gu, 0).astype(np.float32), cv2.INTER_NEAREST)
        gv7, _ = to_720p(np.where(known > 0, gv, 0).astype(np.float32), cv2.INTER_NEAREST)
        k7, _ = to_720p(known, cv2.INTER_NEAREST)
        out.append((a, b, gu7 * s, gv7 * s, k7))
    return out


def block_mean(a, k):
    nby, nbx = 720 // k, 1280 // k
    return a[:nby * k, :nbx * k].reshape(nby, k, nbx, k).sum(axis=(1, 3))


def score_synth(variant, pairs):
    good = wrong = tot = 0
    for a, b, dx, dy in pairs:
        u, v, t, k = flow(variant, a, b)
        use = np.zeros(u.shape, bool)
        use[1:-1, 1:-1] = True
        ok = np.hypot(u - dx, v - dy) <= 2
        good += (t & ok & use).sum()
        wrong += (t & ~ok & use).sum()
        tot += use.sum()
    return 100.0 * good / tot, 100.0 * wrong / tot


def score_mb(variant, pairs):
    good = wrong = tot = 0
    for a, b, gu, gv, kn in pairs:
        u, v, t, k = flow(variant, a, b)
        n = block_mean(kn, k)
        use = n >= 0.9 * k * k
        use[0, :] = use[-1, :] = use[:, 0] = use[:, -1] = False
        n = np.maximum(n, 1)
        tu, tv = block_mean(gu * kn, k) / n, block_mean(gv * kn, k) / n
        ok = np.hypot(u - tu, v - tv) <= 4
        good += (t & ok & use).sum()
        wrong += (t & ~ok & use).sum()
        tot += use.sum()
    return 100.0 * good / tot, 100.0 * wrong / tot


VARIANTS = [
    ("hardware (today)", {"ds": 4}),
    ("bits6", {"ds": 4, "bits": 6}),
    ("bits4", {"ds": 4, "bits": 4}),
    ("r5", {"ds": 4, "r": 5}),
    ("r7", {"ds": 4, "r": 7}),
    ("pyramid", {"ds": 4, "pyramid": True}),
    ("mean4x4", {"ds": 4, "mode": "mean"}),
    ("ds2_bits4", {"ds": 2, "bits": 4}),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("parrot")
    ap.add_argument("mb_images")
    ap.add_argument("mb_gt")
    ap.add_argument("--csv")
    a = ap.parse_args()
    sets = synth_pairs(a.parrot)
    mb = mb_pairs(a.mb_images, a.mb_gt)
    rows = []
    for name, var in VARIANTS:
        r = {"variant": name}
        for s in ["synthetic", "noisy", "brightness"]:
            r[s + "_right"], r[s + "_wrong"] = score_synth(var, sets[s])
        r["mb_right"], r["mb_wrong"] = score_mb(var, mb)
        r["steps_seq_pct"], r["steps_par_pct"], r["mem_kb"] = est_cost(var)
        rows.append(r)
        print("%-17s synth %5.1f/%4.1f  noisy %5.1f/%4.1f  bright %5.1f/%4.1f  MB %5.1f/%4.1f | "
              "frame time seq %5.0f%% par %4.0f%%  mem %4.0f KB"
              % (name, r["synthetic_right"], r["synthetic_wrong"], r["noisy_right"], r["noisy_wrong"],
                 r["brightness_right"], r["brightness_wrong"], r["mb_right"], r["mb_wrong"],
                 r["steps_seq_pct"], r["steps_par_pct"], r["mem_kb"]))
    print("right/wrong = % of blocks shown with a right/wrong vector. Hardware columns: rough estimates.")
    if a.csv:
        keys = list(rows[0].keys())
        with open(a.csv, "w") as f:
            f.write(",".join(keys) + "\n")
            for r in rows:
                f.write(",".join(r[k] if isinstance(r[k], str) else "%.2f" % r[k] for k in keys) + "\n")
        print("saved:", a.csv)


if __name__ == "__main__":
    main()

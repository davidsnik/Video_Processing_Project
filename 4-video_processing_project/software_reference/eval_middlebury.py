"""Endpoint error on the Middlebury flow dataset (the pairs that come with ground truth).

  python eval_middlebury.py IMAGES_DIR GT_DIR [--csv out.csv] [--t-tex/--t-amb/--t-max]

IMAGES_DIR  the extracted "other-data" folder   (other-color-allframes.zip or -twoframes.zip)
GT_DIR      the extracted "other-gt-flow" folder (other-gt-flow.zip)
Both from https://vision.middlebury.edu/flow/data/

How the comparison is made (frame10 -> frame11 of each sequence):
  1. Both frames are centre-cropped to 16:9 and scaled to 1280x720 (factor s, about 2).
  2. The true flow gets the same crop, is multiplied by s and scaled to 1280x720.
  3. For each 32x32 block the true flow is averaged and divided by 4 -> one true vector
     per block in analysis pixels. Blocks with unknown truth are left out.
  4. Our block vector is compared with it.
Columns, all in analysis pixels (x4 = pixels at 720p, x4/s = pixels in the original picture):
  blocks     blocks with known truth (border ring left out)
  gt_mean    mean length of the true vectors = the error of always answering "no motion"
  in_range   share of blocks whose true motion fits in the +-3 search range
  epe_all    mean endpoint error, all blocks
  epe_in     mean endpoint error, blocks whose true motion is in range
  epe_shown  mean endpoint error, blocks that pass the thresholds
  shown      share of blocks that pass the thresholds
"""
import argparse
import glob
import os

import cv2
import numpy as np

from gen_test import imread_rgb
from of_ref import B, DS, R, analyse, prepare

K = DS * B
UNKNOWN = 1e9


def read_flo(path):
    with open(path, "rb") as f:
        magic = np.fromfile(f, np.float32, 1)[0]
        if abs(magic - 202021.25) > 1e-3:
            raise IOError("not a .flo file: %s" % path)
        w, h = np.fromfile(f, np.int32, 2)
        d = np.fromfile(f, np.float32, 2 * w * h).reshape(h, w, 2)
    return d[..., 0], d[..., 1]


def to_720p(img, interp):
    """Centre crop to 16:9, scale to 1280x720. Returns (image, scale factor)."""
    h, w = img.shape[:2]
    ch = int(round(w * 9 / 16.0))
    y0 = (h - ch) // 2
    return cv2.resize(img[y0:y0 + ch], (1280, 720), interpolation=interp), 1280.0 / w


def block_truth(gu, gv):
    """Per-block mean of the true flow in analysis pixels, plus a mask of usable blocks."""
    known = ((np.abs(gu) < UNKNOWN) & (np.abs(gv) < UNKNOWN)).astype(np.float32)
    gu720, s = to_720p(np.where(known > 0, gu, 0).astype(np.float32), cv2.INTER_NEAREST)
    gv720, _ = to_720p(np.where(known > 0, gv, 0).astype(np.float32), cv2.INTER_NEAREST)
    k720, _ = to_720p(known, cv2.INTER_NEAREST)
    nby, nbx = 720 // K, 1280 // K

    def blocks(a):
        return a[:nby * K, :nbx * K].reshape(nby, K, nbx, K).sum(axis=(1, 3))

    n = blocks(k720)
    ok = n >= 0.9 * K * K
    n = np.maximum(n, 1)
    return blocks(gu720 * k720) / n * s / DS, blocks(gv720 * k720) / n * s / DS, ok, s


def mean(x):
    return float(x.mean()) if x.size else float("nan")


def eval_sequence(img_dir, flo_path, th, rules):
    a, _ = to_720p(imread_rgb(os.path.join(img_dir, "frame10.png")), cv2.INTER_LINEAR)
    c, _ = to_720p(imread_rgb(os.path.join(img_dir, "frame11.png")), cv2.INTER_LINEAR)
    u, v, shown = analyse(prepare(a, rules), prepare(c, rules), rules, **th)
    gu, gv, ok, s = block_truth(*read_flo(flo_path))
    ok[0, :] = ok[-1, :] = False
    ok[:, 0] = ok[:, -1] = False
    err = np.hypot(u - gu, v - gv)
    in_range = (np.abs(gu) <= R + 0.5) & (np.abs(gv) <= R + 0.5)
    return {"scale": s, "blocks": int(ok.sum()),
            "gt_mean": mean(np.hypot(gu, gv)[ok]), "in_range": mean(in_range[ok].astype(float)),
            "epe_all": mean(err[ok]), "epe_in": mean(err[ok & in_range]),
            "epe_shown": mean(err[ok & shown]), "shown": mean(shown[ok].astype(float)),
            "wrong_shown": mean((shown & (err > 1.0))[ok].astype(float))}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images_dir")
    ap.add_argument("gt_dir")
    ap.add_argument("--csv")
    ap.add_argument("--rules", choices=["ref", "hls"], default="ref")
    ap.add_argument("--t1", type=int, help="texture threshold (ref: sum, hls: max-min)")
    ap.add_argument("--t2", type=int, help="gap threshold")
    ap.add_argument("--t3", type=int, help="max SAD")
    a = ap.parse_args()
    th = {"t1": a.t1, "t2": a.t2, "t3": a.t3}
    cols = ["blocks", "gt_mean", "in_range", "epe_all", "epe_in", "epe_shown", "shown", "wrong_shown"]
    rows = []
    for flo in sorted(glob.glob(os.path.join(a.gt_dir, "*", "flow10.flo"))):
        name = os.path.basename(os.path.dirname(flo))
        img_dir = os.path.join(a.images_dir, name)
        if os.path.exists(os.path.join(img_dir, "frame11.png")):
            rows.append((name, eval_sequence(img_dir, flo, th, a.rules)))
    if not rows:
        raise SystemExit("no sequence with both images and flow10.flo found")
    print("rules:", a.rules, "thresholds (None = default):", th)
    print("%-12s %5s %6s %8s %9s %8s %7s %10s %7s %8s"
          % ("sequence", "scale", "blocks", "gt_mean", "in_range", "epe_all", "epe_in", "epe_shown", "shown",
             "wrong>1"))
    for name, m in rows:
        print("%-12s %5.2f %6d %8.2f %8.1f%% %8.2f %7.2f %10.2f %6.1f%% %7.1f%%"
              % (name, m["scale"], m["blocks"], m["gt_mean"], 100 * m["in_range"], m["epe_all"],
                 m["epe_in"], m["epe_shown"], 100 * m["shown"], 100 * m["wrong_shown"]))
    if a.csv:
        with open(a.csv, "w") as f:
            f.write("sequence,scale," + ",".join(cols) + ",rules,t1,t2,t3\n")
            for name, m in rows:
                f.write("%s,%.3f,%s,%s,%s,%s,%s\n" % (name, m["scale"], ",".join("%.4f" % m[c] for c in cols),
                                                      a.rules, a.t1, a.t2, a.t3))
        print("saved:", a.csv)


if __name__ == "__main__":
    main()

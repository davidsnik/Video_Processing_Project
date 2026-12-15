"""Look at the optical-flow result on a folder of frames and tune the thresholds.

  python view.py FRAMES_DIR                       count shown blocks per frame
  python view.py FRAMES_DIR --out OUT_DIR         also save overlay PNGs and overlay.mp4
  python view.py FRAMES_DIR --t-tex 256           try other thresholds (--t-amb, --t-max)
  python view.py FRAMES_DIR --hist hist.png       histograms of the three quantities
  python view.py FRAMES_DIR --sweep               table: shown blocks for a range of each threshold

FRAMES_DIR holds 1280x720 PNGs (from gen_test.py). Frames are used in name order.
"""
import argparse
import glob
import os

import cv2
import numpy as np

from gen_test import imread_rgb, imwrite_rgb
from of_ref import (analyse, block_flow, box_down, confident, make_lut, moving, prepare, render, texture,
                    to_gray)

DEFAULTS = {"t_tex": 128, "t_amb": 32, "t_max": 2000}
SWEEP = {"t_tex": [32, 64, 128, 256, 512],
         "t_amb": [8, 16, 32, 64, 128],
         "t_max": [500, 1000, 2000, 4000]}


def raw_flow(frames_dir, limit=None):
    """Yields (index, rgb_cur, u, v, best, second, tex) for each adjacent frame pair."""
    paths = sorted(glob.glob(os.path.join(frames_dir, "*.png")))
    if limit:
        paths = paths[:limit]
    if len(paths) < 2:
        raise IOError("need at least 2 PNG frames in %s" % frames_dir)
    prev = None
    for i, p in enumerate(paths):
        rgb = imread_rgb(p)
        small = box_down(to_gray(rgb))
        if prev is not None:
            u, v, best, second = block_flow(prev, small)
            yield i, rgb, u, v, best, second, texture(prev)
        prev = small


def save_hist(raw, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    tex = np.concatenate([r[6].ravel() for r in raw]).astype(np.int32)
    best = np.concatenate([r[4].ravel() for r in raw]).astype(np.int32)
    gap = np.concatenate([(r[5].astype(np.int32) - r[4]).ravel() for r in raw])
    moving = np.concatenate([((r[2] != 0) | (r[3] != 0)).ravel() for r in raw])
    fig, ax = plt.subplots(1, 3, figsize=(15, 4))
    for a, data, name, key in [(ax[0], tex, "texture", "t_tex"),
                               (ax[1], gap, "second - best", "t_amb"),
                               (ax[2], best, "best SAD", "t_max")]:
        hi = max(np.percentile(data, 99), 1.5 * DEFAULTS[key])   # keep the default line in view
        bins = np.linspace(0, hi, 60)
        a.hist(data[~moving], bins, alpha=0.6, label="(u,v) = (0,0)")
        a.hist(data[moving], bins, alpha=0.6, label="(u,v) != (0,0)")
        a.axvline(DEFAULTS[key], color="k", ls="--", label="default %d" % DEFAULTS[key])
        a.set_title(name)
        a.set_yscale("log")
        a.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    print("histogram saved:", path)


def print_sweep(raw, th):
    n_blocks = raw[0][2].size
    print("\nsweep (other two thresholds stay at %s)" % th)
    for key in ("t_tex", "t_amb", "t_max"):
        print("  %s" % key)
        for val in SWEEP[key]:
            t = dict(th)
            t[key] = val
            shown = [confident(r[2], r[3], r[4], r[5], r[6], **t).sum() for r in raw]
            print("    %5d : %7.1f blocks/frame (%.1f%%)"
                  % (val, np.mean(shown), 100.0 * np.mean(shown) / n_blocks))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("frames_dir")
    ap.add_argument("--out", help="folder for overlay PNGs and overlay.mp4")
    ap.add_argument("--t-tex", type=int, default=DEFAULTS["t_tex"])
    ap.add_argument("--t-amb", type=int, default=DEFAULTS["t_amb"])
    ap.add_argument("--t-max", type=int, default=DEFAULTS["t_max"])
    ap.add_argument("--limit", type=int, help="use only the first N frames")
    ap.add_argument("--fps", type=float, default=30, help="frame rate of overlay.mp4")
    ap.add_argument("--hist", help="save histograms to this PNG")
    ap.add_argument("--sweep", action="store_true", help="threshold sweep (rules=ref only)")
    ap.add_argument("--rules", choices=["ref", "hls"], default="ref",
                    help="hls = block_matching.cpp rules; --t-* options are then ignored")
    a = ap.parse_args()
    if a.rules == "hls":
        return run_hls(a)
    th = {"t_tex": a.t_tex, "t_amb": a.t_amb, "t_max": a.t_max}

    raw = list(raw_flow(a.frames_dir, a.limit))
    lut = make_lut()
    writer = None
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        writer = cv2.VideoWriter(os.path.join(a.out, "overlay.mp4"),
                                 cv2.VideoWriter_fourcc(*"mp4v"), a.fps, (1280, 720))
    counts = []
    for i, rgb, u, v, best, second, tex in raw:
        valid = confident(u, v, best, second, tex, **th)
        counts.append(int(valid.sum()))
        if valid.any():                      # most common shown vector, as a quick sanity hint
            pairs, n = np.unique(np.stack([u[valid], v[valid]], 1), axis=0, return_counts=True)
            top = "most common (%d,%d)" % tuple(pairs[n.argmax()])
        else:
            top = ""
        print("frame %3d: shown %4d / %d  %s" % (i, counts[-1], valid.size, top))
        if a.out:
            out = render(rgb, u, v, valid, lut)
            imwrite_rgb(os.path.join(a.out, "o%03d.png" % i), out)
            writer.write(cv2.cvtColor(out, cv2.COLOR_RGB2BGR))
    if writer is not None:
        writer.release()
        print("overlay saved in:", a.out)
    print("thresholds %s -> average %.1f blocks/frame shown (%.2f%%), max %d"
          % (th, np.mean(counts), 100.0 * np.mean(counts) / raw[0][2].size, max(counts)))
    if a.hist:
        save_hist(raw, a.hist)
    if a.sweep:
        print_sweep(raw, th)


def run_hls(a):
    """Overlay with the hardware rules: colour = trusted moving vectors."""
    paths = sorted(glob.glob(os.path.join(a.frames_dir, "*.png")))[:a.limit]
    lut = make_lut()
    writer = None
    if a.out:
        os.makedirs(a.out, exist_ok=True)
        writer = cv2.VideoWriter(os.path.join(a.out, "overlay.mp4"),
                                 cv2.VideoWriter_fourcc(*"mp4v"), a.fps, (1280, 720))
    prev, counts = None, []
    for i, p in enumerate(paths):
        rgb = imread_rgb(p)
        small = prepare(rgb, "hls")
        if prev is not None:
            u, v, trusted = analyse(prev, small, "hls")
            mv = moving(u, v, trusted)
            counts.append((int(trusted.sum()), int(mv.sum())))
            print("frame %3d: trusted %4d, moving %4d / %d" % (i, counts[-1][0], counts[-1][1], u.size))
            if a.out:
                out = render(rgb, u, v, mv, lut)
                imwrite_rgb(os.path.join(a.out, "o%03d.png" % i), out)
                writer.write(cv2.cvtColor(out, cv2.COLOR_RGB2BGR))
        prev = small
    if writer is not None:
        writer.release()
        print("overlay saved in:", a.out)
    t, m = np.mean(counts, axis=0)
    print("rules hls -> average trusted %.1f%%, moving shown %.1f%%" % (100 * t / 880, 100 * m / 880))


if __name__ == "__main__":
    main()

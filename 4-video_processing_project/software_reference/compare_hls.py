"""Compare the HLS (streamulator) output frames with the software reference, pixel by pixel.

  python compare_hls.py IN_DIR HLS_OUT_DIR --delay 2
  python compare_hls.py IN_DIR HLS_OUT_DIR --search          try delay 0..4, report each
  options: --t-tex/--t-amb/--t-max (must equal the hardware register values)
           --diff-dir DIR   save pictures that mark the differing pixels in red
           --vectors FILE   also compare per-block vectors dumped by the HLS testbench

IN_DIR      the input PNGs given to streamulator (from gen_test.py)
HLS_OUT_DIR the PNGs streamulator wrote; used in name order, k-th output <-> k-th input

Delay model (agree the number with the hardware side):
  output frame k = input frame k, overlaid with the flow from input frame k-d-1 to k-d.
  d = 0 is the ideal case; the proposal suggests about d = 2.
  The first d+1 output frames have no flow yet; they are reported as "startup" and not counted.

--vectors file format, one line per block:  frame by bx u v shown
  frame = index of the CURRENT input frame of the pair, by/bx = block row/column, shown = 0 or 1.
"""
import argparse
import glob
import os

import numpy as np

from gen_test import imread_rgb, imwrite_rgb
from of_ref import B, DS, box_down, block_flow, confident, make_lut, render, texture, to_gray

K = DS * B


def load_dir(folder):
    paths = sorted(glob.glob(os.path.join(folder, "*.png")))
    if not paths:
        raise IOError("no PNG files in %s" % folder)
    return paths


def reference_flows(in_paths, th):
    """flows[j] = (u, v, shown) for the pair (j-1, j); flows[0] is None."""
    small = [box_down(to_gray(imread_rgb(p))) for p in in_paths]
    flows = [None]
    for j in range(1, len(small)):
        u, v, best, second = block_flow(small[j - 1], small[j])
        flows.append((u, v, confident(u, v, best, second, texture(small[j - 1]), **th)))
    return flows


def describe(diff):
    """Which 32x32 blocks contain differing pixels, and a hint about where they are."""
    nby, nbx = diff.shape[0] // K, diff.shape[1] // K
    blk = diff[:nby * K, :nbx * K].reshape(nby, K, nbx, K).any(axis=(1, 3))
    n = int(blk.sum())
    border = blk.copy()
    border[1:-1, 1:-1] = False
    below = bool(diff[nby * K:].any())
    if n == 0:
        hint = "only in the rows below the last block row" if below else ""
    elif diff.mean() > 0.9:
        hint = "almost every pixel: check channel order / blend formula / wrong frame"
    elif border.sum() == n:
        hint = "only border blocks: check the out-of-bounds rule"
    elif n == nby * nbx:
        hint = "every block: check delay, thresholds or colour table"
    else:
        hint = "scattered blocks: check tie-break, thresholds, texture"
    first = ["(row %d, col %d)" % tuple(c) for c in np.argwhere(blk)[:5]]
    return n, hint, first


def compare(in_paths, out_paths, flows, d, lut, diff_dir=None, quiet=False):
    """Returns (total differing pixels, frames compared)."""
    total, used = 0, 0
    for k in range(min(len(in_paths), len(out_paths))):
        j = k - d
        if j < 1:
            if not quiet:
                print("  frame %3d: startup (no flow yet), skipped" % k)
            continue
        rgb = imread_rgb(in_paths[k])
        hls = imread_rgb(out_paths[k])
        if hls.shape != rgb.shape:
            raise ValueError("size mismatch at frame %d: %s vs %s" % (k, hls.shape, rgb.shape))
        u, v, shown = flows[j]
        gold = render(rgb, u, v, shown, lut)
        diff = (gold != hls).any(axis=2)
        cnt = int(diff.sum())
        total += cnt
        used += 1
        if not quiet:
            if cnt == 0:
                print("  frame %3d: identical (%d blocks shown)" % (k, int(shown.sum())))
            else:
                n, hint, first = describe(diff)
                print("  frame %3d: %d pixels differ in %d blocks; %s; first: %s"
                      % (k, cnt, n, hint, ", ".join(first)))
        if diff_dir and cnt:
            os.makedirs(diff_dir, exist_ok=True)
            mark = hls.copy()
            mark[diff] = (255, 0, 0)
            imwrite_rgb(os.path.join(diff_dir, "diff%03d.png" % k), mark)
    return total, used


def compare_vectors(path, flows):
    bad, seen = 0, 0
    for line in open(path):
        parts = line.split()
        if len(parts) != 6 or parts[0].startswith("#"):
            continue
        j, by, bx, hu, hv, hs = [int(x) for x in parts]
        if not 1 <= j < len(flows):
            continue
        u, v, shown = flows[j]
        seen += 1
        if (int(u[by, bx]), int(v[by, bx]), int(shown[by, bx])) != (hu, hv, hs):
            bad += 1
            if bad <= 10:
                print("  pair %d block (row %d, col %d): HLS (%d,%d,shown=%d)  reference (%d,%d,shown=%d)"
                      % (j, by, bx, hu, hv, hs, u[by, bx], v[by, bx], shown[by, bx]))
    print("vectors: %d of %d blocks differ" % (bad, seen))
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("in_dir")
    ap.add_argument("hls_out_dir")
    ap.add_argument("--delay", type=int, default=2)
    ap.add_argument("--search", action="store_true", help="try delay 0..4")
    ap.add_argument("--t-tex", type=int, default=128)
    ap.add_argument("--t-amb", type=int, default=32)
    ap.add_argument("--t-max", type=int, default=2000)
    ap.add_argument("--diff-dir")
    ap.add_argument("--vectors")
    a = ap.parse_args()
    th = {"t_tex": a.t_tex, "t_amb": a.t_amb, "t_max": a.t_max}
    in_paths, out_paths = load_dir(a.in_dir), load_dir(a.hls_out_dir)
    print("%d input frames, %d HLS output frames, thresholds %s" % (len(in_paths), len(out_paths), th))
    if len(in_paths) != len(out_paths):
        print("note: frame counts differ; comparing the first %d" % min(len(in_paths), len(out_paths)))
    flows = reference_flows(in_paths, th)
    lut = make_lut()

    if a.search:
        best = None
        for d in range(5):
            total, used = compare(in_paths, out_paths, flows, d, lut, quiet=True)
            if used == 0:
                print("delay %d: not enough frames" % d)
                continue
            print("delay %d: %d differing pixels over %d frames" % (d, total, used))
            if best is None or total < best[0]:
                best = (total, d)
        if best:
            print("best delay: %d%s" % (best[1], "  (exact match)" if best[0] == 0 else ""))
            print("note: a sequence where every pair has the same motion cannot tell delays apart")
    else:
        print("delay %d:" % a.delay)
        total, used = compare(in_paths, out_paths, flows, a.delay, lut, a.diff_dir)
        print("RESULT: %d differing pixels over %d compared frames -> %s"
              % (total, used, "MATCH" if total == 0 and used else "MISMATCH" if used else "NOTHING COMPARED"))
    if a.vectors:
        compare_vectors(a.vectors, flows)


if __name__ == "__main__":
    main()

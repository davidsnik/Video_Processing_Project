"""Speed of the software optical flow. Same script on the PC and on the PYNQ ARM.

  python bench.py FRAMES_DIR              time the frames in a folder (1280x720 PNGs)
  python bench.py --synthetic             no files needed: random frames made in memory
  options: --pairs 30  --repeats 3  --csv speed.csv  --label "PYNQ ARM"

What is timed, per flow update (one new frame arriving):
  gray     RGB -> grey of the new frame
  down     4x4 averaging to 320x180
  match    block matching, 49 candidates x 880 blocks
  conf     texture + confidence test
  render   colour overlay on the 720p frame
Frames are loaded into memory first; disk reading is NOT timed.
Needs only NumPy (plus cv2 or PIL to read PNGs). Python 3.6 compatible.
"""
import argparse
import glob
import os
import platform
import time

import numpy as np

from of_ref import box_down, block_flow, confident, make_lut, render, texture, to_gray

STAGES = ["gray", "down", "match", "conf", "render"]


def load_frames(folder, n):
    paths = sorted(glob.glob(os.path.join(folder, "*.png")))[:n]
    if len(paths) < 2:
        raise IOError("need at least 2 PNG frames in %s" % folder)
    try:
        import cv2
        return [cv2.cvtColor(cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
                for p in paths]
    except ImportError:
        from PIL import Image
        return [np.array(Image.open(p).convert("RGB")) for p in paths]


def synthetic_frames(n):
    """Random 16-px tiles, shifted 4 px per frame. Content does not change the run time much."""
    rng = np.random.RandomState(0)
    t = rng.randint(0, 256, (49, 100, 3)).astype(np.uint8)
    big = np.repeat(np.repeat(t, 16, axis=0), 16, axis=1)
    return [np.ascontiguousarray(big[32:752, 32 + 4 * (i % 16):32 + 4 * (i % 16) + 1280]) for i in range(n)]


def run_once(frames, lut):
    """One pass over all frame pairs. Returns (total seconds, seconds per stage)."""
    t = dict.fromkeys(STAGES, 0.0)
    clock = time.perf_counter
    prev = box_down(to_gray(frames[0]))          # first frame: not timed, there is no flow yet
    start = clock()
    for rgb in frames[1:]:
        a = clock()
        g = to_gray(rgb)
        b = clock()
        cur = box_down(g)
        c = clock()
        u, v, best, second = block_flow(prev, cur)
        d = clock()
        valid = confident(u, v, best, second, texture(prev))
        e = clock()
        render(rgb, u, v, valid, lut)
        f = clock()
        t["gray"] += b - a
        t["down"] += c - b
        t["match"] += d - c
        t["conf"] += e - d
        t["render"] += f - e
        prev = cur
    return clock() - start, t


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("frames_dir", nargs="?")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--pairs", type=int, default=30, help="frame pairs per pass")
    ap.add_argument("--repeats", type=int, default=3, help="passes; the median one is reported")
    ap.add_argument("--csv", help="append one result line to this file")
    ap.add_argument("--label", default=platform.machine(), help="name of this platform in the CSV")
    a = ap.parse_args()
    if a.synthetic:
        frames = synthetic_frames(a.pairs + 1)
    elif a.frames_dir:
        frames = load_frames(a.frames_dir, a.pairs + 1)
    else:
        ap.error("give FRAMES_DIR or --synthetic")
    pairs = len(frames) - 1
    lut = make_lut()

    run_once(frames[:3], lut)                    # warm-up, not counted
    runs = sorted((run_once(frames, lut) for _ in range(a.repeats)), key=lambda r: r[0])
    total, st = runs[len(runs) // 2]             # median pass
    fps = pairs / total

    print("platform: %s, Python %s, NumPy %s" % (a.label, platform.python_version(), np.__version__))
    print("%d frame pairs x %d passes; all passes: %s updates/s"
          % (pairs, a.repeats, ", ".join("%.2f" % (pairs / r[0]) for r in runs)))
    print("median: %.2f flow updates/s  (%.1f ms per update)" % (fps, 1000 * total / pairs))
    for s in STAGES:
        print("  %-7s %8.2f ms  %5.1f%%" % (s, 1000 * st[s] / pairs, 100 * st[s] / total))

    if a.csv:
        new = not os.path.exists(a.csv)
        with open(a.csv, "a") as f:
            if new:
                f.write("label,pairs,updates_per_s,ms_per_update," + ",".join("ms_" + s for s in STAGES) + "\n")
            f.write("%s,%d,%.3f,%.3f,%s\n" % (a.label, pairs, fps, 1000 * total / pairs,
                                               ",".join("%.3f" % (1000 * st[s] / pairs) for s in STAGES)))
        print("appended to:", a.csv)


if __name__ == "__main__":
    main()

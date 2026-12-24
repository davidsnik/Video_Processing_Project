"""Speed of the software optical flow. Same script on the PC and on the PYNQ ARM.

  python bench.py FRAMES_DIR              time the frames in a folder (1280x720 PNGs)
  python bench.py --synthetic             no files needed: random frames made in memory
  options: --rules hls|ref  --impl numpy|c  --draw  --pairs 30  --repeats 3  --csv speed.csv
           --label "PYNQ ARM"

--rules hls (default): what the FPGA block computes. One update = one 1280x720 frame in,
880 result words out (dx, dy, trusted), the content of one snapshot.
  small    grey value of every 4th pixel of every 4th row -> 320x180
  match    block matching: 880 blocks, up to 49 candidates each
  conf     contrast and the three trust tests, packing into words
  --impl numpy  of_ref.py (the model the hardware was checked against)
  --impl c      c_ref/block_match.c through ctypes; needs a C compiler (see c_flow.py).
                match and conf are one C function and are timed together as "match".
  Before timing, the C result is compared with the NumPy result on the first frames.

--rules ref: the original software rules (4x4 averaging, colour overlay), NumPy only:
  gray, down, match, conf, render.

  --draw        adds the stage "draw": decode the words, apply the display filters and draw
                the arrows on the 1280x720 frame (live_view.draw_motion). With it one update is
                frame in -> frame with arrows out, the frame rate of a software-only output
                stream. Its time grows with the number of arrows and dots, which is printed.

Frames are loaded into memory first; disk reading is NOT timed.
Needs only NumPy (plus cv2 or PIL to read PNGs and for --draw).
Runs on Python 3.6 with NumPy 1.13 (the versions of the PYNQ v2.5 image) and on current versions.
"""
import argparse
import glob
import os
import platform
import time

import numpy as np

from of_ref import (box_down, block_flow, confident, encode_snapshot, flow_hls, make_lut, render, texture,
                    to_gray)

STAGES = {"ref": ["gray", "down", "match", "conf", "render"], "hls": ["small", "match", "conf"]}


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


def run_ref(frames, lut):
    """Original software rules. One pass over all frame pairs: (total seconds, seconds per stage)."""
    t = dict.fromkeys(STAGES["ref"], 0.0)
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


def small_numpy(rgb):
    """Every 4th pixel first, then grey: the same values as subsample(to_gray(rgb)), 16x less work."""
    return to_gray(np.ascontiguousarray(rgb[::4, ::4]))


class Drawer:
    """Stage "draw": words -> filtered vectors -> arrows on a copy of the frame."""

    def __init__(self, radius):
        from flow_filters import DisplayFilter
        from live_view import draw_motion
        from of_ref import decode_snapshot
        self.filter = DisplayFilter(radius=radius)
        self.draw_motion, self.decode = draw_motion, decode_snapshot
        self.ids = np.zeros(2, np.uint32)
        self.arrows = self.dots = self.updates = 0

    def __call__(self, canvas, words):
        _, _, dx, dy, trusted = self.decode(np.concatenate([self.ids, words]))
        shown = self.filter(dx, dy, trusted)
        self.draw_motion(canvas, dx, dy, shown)
        moving = shown & ((dx != 0) | (dy != 0))
        self.arrows += int(moving.sum())
        self.dots += int(shown.sum()) - int(moving.sum())
        self.updates += 1


def run_hls_numpy(frames, settings, drawer=None):
    t = dict.fromkeys(STAGES["hls"] + ["draw"], 0.0)
    clock = time.perf_counter
    prev = small_numpy(frames[0])
    untimed = 0.0
    start = clock()
    for rgb in frames[1:]:
        a = clock()
        cur = small_numpy(rgb)
        b = clock()
        u, v, best, second = block_flow_hls(prev, cur, settings[3])
        c = clock()
        words = words_hls(prev, u, v, best, second, settings)
        d = clock()
        t["small"] += b - a
        t["match"] += c - b
        t["conf"] += d - c
        if drawer:
            untimed += draw_stage(drawer, rgb, words, t)
        prev = cur
    return clock() - start - untimed, t, words


def draw_stage(drawer, rgb, words, t):
    """Draws on a copy, so that the frames stay clean for the next pass. Returns the copy time,
    which is not counted: a real pipeline draws on the frame it received."""
    clock = time.perf_counter
    a = clock()
    canvas = rgb.copy()
    b = clock()
    drawer(canvas, words)
    t["draw"] += clock() - b
    return b - a


def block_flow_hls(prev, cur, radius):
    from of_ref import hls_candidates
    return block_flow(prev, cur, r=radius, order=hls_candidates(radius))


def words_hls(prev, u, v, best, second, settings):
    from of_ref import B, confident_hls, contrast
    conf = confident_hls(best, second, contrast(prev), settings[0], settings[1], B * B * settings[2])
    return encode_snapshot(u, v, conf)[2:]


def run_hls_c(frames, settings, c, drawer=None):
    t = dict.fromkeys(STAGES["hls"] + ["draw"], 0.0)
    clock = time.perf_counter
    prev = c.small(frames[0])
    untimed = 0.0
    start = clock()
    for rgb in frames[1:]:
        a = clock()
        cur = c.small(rgb)
        b = clock()
        words = c.flow(prev, cur, *settings)
        d = clock()
        t["small"] += b - a
        t["match"] += d - b
        if drawer:
            untimed += draw_stage(drawer, rgb, words, t)
        prev = cur
    return clock() - start - untimed, t, words


def check_c(frames, settings, c):
    """The C library must give the same words as the NumPy model. Returns the blocks compared."""
    n = min(len(frames), 6)
    for i in range(1, n):
        a, b = small_numpy(frames[i - 1]), small_numpy(frames[i])
        if not (c.small(frames[i]) == b).all():
            raise SystemExit("C and NumPy differ in the 320x180 image of frame %d" % i)
        u, v, conf, _, _ = flow_hls(a, b, *settings)
        if not (c.flow(a, b, *settings) == encode_snapshot(u, v, conf)[2:]).all():
            raise SystemExit("C and NumPy differ in the vectors of frame pair %d" % i)
    return 880 * (n - 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("frames_dir", nargs="?")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--rules", default="hls", choices=["hls", "ref"])
    ap.add_argument("--impl", default="numpy", choices=["numpy", "c"])
    ap.add_argument("--settings", type=int, nargs=4, default=[16, 64, 24, 3],
                    metavar=("CONTRAST", "GAP", "MEAN_SAD", "RADIUS"), help="for --rules hls")
    ap.add_argument("--rgba", action="store_true", help="4 bytes per pixel, as the frames of hdmi_in on the board")
    ap.add_argument("--draw", action="store_true",
                    help="for --rules hls: also filter the vectors and draw the arrows on the frame")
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
    if a.rules == "ref" and a.impl == "c":
        ap.error("--impl c exists for --rules hls only")
    if a.rgba:
        frames = [np.ascontiguousarray(np.dstack([f, np.full(f.shape[:2], 255, np.uint8)])) for f in frames]
    pairs = len(frames) - 1
    settings = tuple(a.settings)
    drawer = Drawer(settings[3]) if a.draw and a.rules == "hls" else None
    stages = STAGES[a.rules] + (["draw"] if drawer else [])

    print("platform: %s, Python %s, NumPy %s" % (a.label, platform.python_version(), np.__version__))
    if a.rules == "ref":
        lut = make_lut()
        run = lambda fr: run_ref(fr, lut)[:2]                                   # noqa: E731
        what = "original software rules, NumPy"
    elif a.impl == "numpy":
        run = lambda fr: run_hls_numpy(fr, settings, drawer)[:2]                # noqa: E731
        what = "hardware rules %s, NumPy" % (settings,)
    else:
        from c_flow import CFlow
        c = CFlow()
        if c.build_command:
            print("built:", c.build_command)
        print("C result equals the NumPy model on %d blocks of these frames" % check_c(frames, settings, c))
        run = lambda fr: run_hls_c(fr, settings, c, drawer)[:2]                 # noqa: E731
        what = "hardware rules %s, C (%s)" % (settings, os.path.basename(c.path))

    run(frames[:3])                              # warm-up, not counted
    runs = sorted((run(frames) for _ in range(a.repeats)), key=lambda r: r[0])
    total, st = runs[len(runs) // 2]             # median pass
    fps = pairs / total

    print("%s; %d bytes per pixel%s" % (what, frames[0].shape[2], "; with drawing" if drawer else ""))
    print("%d frame pairs x %d passes; all passes: %s updates/s"
          % (pairs, a.repeats, ", ".join("%.2f" % (pairs / r[0]) for r in runs)))
    print("median: %.2f flow updates/s  (%.3f ms per update)" % (fps, 1000 * total / pairs))
    for s in stages:
        if a.impl == "c" and s == "conf":
            print("  %-7s (inside match)" % s)
        else:
            print("  %-7s %8.3f ms  %5.1f%%" % (s, 1000 * st[s] / pairs, 100 * st[s] / total))

    if drawer:
        print("  drawn per update: %.0f arrows, %.0f dots (the drawing time grows with these numbers)"
              % (drawer.arrows / float(drawer.updates), drawer.dots / float(drawer.updates)))

    if a.csv:
        new = not os.path.exists(a.csv)
        with open(a.csv, "a") as f:
            if new:
                f.write("label,rules,impl,pairs,updates_per_s,ms_per_update,stages\n")
            f.write("%s,%s,%s,%d,%.3f,%.4f,%s\n" % (a.label, a.rules, a.impl + ("+draw" if drawer else ""), pairs,
                                                     fps, 1000 * total / pairs,
                                                     " ".join("%s=%.4f" % (s, 1000 * st[s] / pairs) for s in stages)))
        print("appended to:", a.csv)


if __name__ == "__main__":
    main()

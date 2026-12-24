"""Second opinion on real video, which has no ground truth.

  python check_real_video.py VIDEO.mp4 [--start 60] [--frames 120]

Compares the hardware-rule vectors (of_ref.py, rules="hls") with OpenCV's Farneback dense
optical flow, a different, sub-pixel method. Farneback is NOT ground truth: it also fails on
repeating patterns and large motion. Agreement means two independent methods say the same;
disagreement marks blocks worth looking at.

Per trusted block, Farneback's median flow over the 32x32 block is converted to vector units
(1 unit = 4 video pixels). Reported over all frame pairs:
  trusted    share of blocks the hardware rules trust
  agree      share of trusted blocks within 1 unit of Farneback
  moving_agree   the same, only for trusted non-zero vectors (the arrows a viewer sees)
With --filters, three more lines give the arrows that remain after the display filters of
flow_filters.py (rim, neighbours, both) and how many of those agree with Farneback.
"""
import argparse

import cv2
import numpy as np

from flow_filters import neighbour_ok, rim_ok
from of_ref import analyse, prepare


def block_median(flow, nby=22, nbx=40, k=32):
    f = flow[:nby * k, :nbx * k].reshape(nby, k, nbx, k, 2)
    return np.median(f, axis=(1, 3)) / 4.0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("--start", type=int, default=60)
    ap.add_argument("--frames", type=int, default=120)
    ap.add_argument("--every", type=int, default=4, help="check every N-th frame pair (Farneback is slow)")
    ap.add_argument("--filters", action="store_true", help="also report the arrows left by the display filters")
    a = ap.parse_args()
    kept = {"rim": [0, 0], "neighbours": [0, 0], "rim + neighbours": [0, 0]}
    cap = cv2.VideoCapture(a.video)
    cap.set(cv2.CAP_PROP_POS_FRAMES, a.start)
    prev_bgr = prev_small = None
    n_blocks = n_trusted = n_agree = n_moving = n_moving_agree = 0
    for i in range(a.frames):
        ok, bgr = cap.read()
        if not ok:
            break
        small = prepare(bgr[:, :, ::-1], "hls")
        if prev_small is not None and i % a.every == 0:
            u, v, trusted = analyse(prev_small, small, "hls")
            g0 = cv2.cvtColor(prev_bgr, cv2.COLOR_BGR2GRAY)
            g1 = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
            flow = cv2.calcOpticalFlowFarneback(g0, g1, None, 0.5, 4, 21, 3, 5, 1.1, 0)
            fm = block_median(flow)
            close = np.hypot(u - fm[..., 0], v - fm[..., 1]) <= 1.0
            mv = trusted & ((u != 0) | (v != 0))
            n_blocks += u.size
            n_trusted += int(trusted.sum())
            n_agree += int((trusted & close).sum())
            n_moving += int(mv.sum())
            n_moving_agree += int((mv & close).sum())
            rim, nb = rim_ok(u, v), neighbour_ok(u, v)
            for name, keep in (("rim", rim), ("neighbours", nb), ("rim + neighbours", rim & nb)):
                kept[name][0] += int((mv & keep).sum())
                kept[name][1] += int((mv & keep & close).sum())
        prev_bgr, prev_small = bgr, small
    pct = lambda x, y: 100.0 * x / y if y else float("nan")
    print("%-24s trusted %5.1f%%  agree %5.1f%%  arrows %5.1f%% of blocks, arrows agree %5.1f%%"
          % (a.video.replace("\\", "/").split("/")[-1], pct(n_trusted, n_blocks), pct(n_agree, n_trusted),
             pct(n_moving, n_blocks), pct(n_moving_agree, n_moving)))
    if a.filters:
        for name in ("rim", "neighbours", "rim + neighbours"):
            shown, agree = kept[name]
            print("    filter %-17s arrows %5.1f%% of blocks, arrows agree %5.1f%%  (arrows removed: %d, "
                  "of which %d agreed)" % (name + ":", pct(shown, n_blocks), pct(agree, shown), n_moving - shown,
                                           n_moving_agree - agree))


if __name__ == "__main__":
    main()

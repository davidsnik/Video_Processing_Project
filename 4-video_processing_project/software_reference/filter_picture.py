"""One frame pair of a video, drawn without and with the display filters, side by side.

  python filter_picture.py VIDEO.mp4 OUT.jpg [--frame 60] [--width 640]

Left: every trusted vector of the hardware rules. Right: after the rim and neighbour
filters of flow_filters.py. Drawn with live_view.draw_motion on the older frame of the pair.
"""
import argparse

import cv2
import numpy as np

from flow_filters import DisplayFilter, moving
from live_view import draw_motion
from of_ref import flow_hls, subsample, to_gray


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("out")
    ap.add_argument("--frame", type=int, default=60, help="older frame of the pair")
    ap.add_argument("--width", type=int, default=640, help="width of each half")
    a = ap.parse_args()
    cap = cv2.VideoCapture(a.video)
    cap.set(cv2.CAP_PROP_POS_FRAMES, a.frame)
    ok0, f0 = cap.read()
    ok1, f1 = cap.read()
    if not (ok0 and ok1):
        raise SystemExit("cannot read frames %d and %d" % (a.frame, a.frame + 1))
    rgb0, rgb1 = (np.ascontiguousarray(f[:, :, ::-1]) for f in (f0, f1))
    u, v, trusted, _, _ = flow_hls(subsample(to_gray(rgb0)), subsample(to_gray(rgb1)))
    shown = DisplayFilter()(u, v, trusted)
    step = 1280 // a.width
    halves = []
    for mask in (trusted, shown):
        halves.append(draw_motion(np.ascontiguousarray(rgb0[::step, ::step]), u, v, mask))
    gap = np.full((halves[0].shape[0], 8, 3), 255, np.uint8)
    cv2.imwrite(a.out, np.hstack([halves[0], gap, halves[1]])[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, 88])
    print("frames %d -> %d: arrows without filters %d, with filters %d; dots %d and %d"
          % (a.frame, a.frame + 1, moving(u, v, trusted).sum(), moving(u, v, shown).sum(),
             (trusted & ~moving(u, v, trusted)).sum(), (shown & ~moving(u, v, shown)).sum()))


if __name__ == "__main__":
    main()

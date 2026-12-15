"""PC demo of what the board will show: hardware rules, arrows drawn on the video.

  python demo_arrows.py VIDEO.mp4 OUT_DIR [--start 0] [--frames 120] [--gain 4] [--snap N]

Reads consecutive frames (no frame skipping, like the live 60 Hz HDMI input), runs
of_ref.py with rules="hls" (bit-identical to block_matching.cpp in C simulation) and
draws, per 32x32 block:
  arrow       trusted moving vector (length = motion x gain, in video pixels)
  blue dot    trusted (0,0): reliable "not moving"
  nothing     not trusted
Writes OUT_DIR/demo.mp4 and OUT_DIR/snap.jpg (frame --snap, default the middle one).
The input video must be 1280x720.
"""
import argparse
import os

import cv2
import numpy as np

from of_ref import analyse, prepare

BLOCK_VIDEO = 32
UNIT = 4                  # one vector unit = 4 video pixels


def draw(bgr, u, v, trusted, gain):
    out = bgr.copy()
    for by in range(u.shape[0]):
        for bx in range(u.shape[1]):
            if not trusted[by, bx]:
                continue
            cx, cy = bx * BLOCK_VIDEO + BLOCK_VIDEO // 2, by * BLOCK_VIDEO + BLOCK_VIDEO // 2
            if u[by, bx] == 0 and v[by, bx] == 0:
                cv2.circle(out, (cx, cy), 2, (255, 140, 0), -1, cv2.LINE_AA)
            else:
                tip = (int(cx + gain * UNIT * u[by, bx]), int(cy + gain * UNIT * v[by, bx]))
                cv2.arrowedLine(out, (cx, cy), tip, (0, 0, 0), 4, cv2.LINE_AA, tipLength=0.3)
                cv2.arrowedLine(out, (cx, cy), tip, (0, 255, 255), 2, cv2.LINE_AA, tipLength=0.3)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("out_dir")
    ap.add_argument("--start", type=int, default=0, help="first frame index")
    ap.add_argument("--frames", type=int, default=120)
    ap.add_argument("--gain", type=float, default=4.0, help="arrow length multiplier")
    ap.add_argument("--snap", type=int, help="frame (counted from --start) saved as snap.jpg")
    a = ap.parse_args()
    cap = cv2.VideoCapture(a.video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    cap.set(cv2.CAP_PROP_POS_FRAMES, a.start)
    os.makedirs(a.out_dir, exist_ok=True)
    writer = cv2.VideoWriter(os.path.join(a.out_dir, "demo.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), fps,
                             (1280, 720))
    snap = a.frames // 2 if a.snap is None else a.snap
    prev, stats = None, []
    for i in range(a.frames):
        ok, bgr = cap.read()
        if not ok:
            break
        if bgr.shape[:2] != (720, 1280):
            raise SystemExit("video must be 1280x720, got %dx%d" % (bgr.shape[1], bgr.shape[0]))
        small = prepare(bgr[:, :, ::-1], "hls")
        if prev is None:
            out = bgr
        else:
            u, v, trusted = analyse(prev, small, "hls")
            mv = trusted & ((u != 0) | (v != 0))
            stats.append((trusted.mean(), mv.mean()))
            out = draw(bgr, u, v, trusted, a.gain)
        writer.write(out)
        if i == snap:
            cv2.imwrite(os.path.join(a.out_dir, "snap.jpg"), out, [cv2.IMWRITE_JPEG_QUALITY, 85])
        prev = small
    writer.release()
    t, m = np.mean(stats, axis=0)
    print("%s: %d frames at %.0f fps, trusted %.1f%%, moving arrows %.1f%% of blocks"
          % (os.path.basename(a.video), len(stats) + 1, fps, 100 * t, 100 * m))


if __name__ == "__main__":
    main()

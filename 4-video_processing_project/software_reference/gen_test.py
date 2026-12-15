"""Test-data generator for the optical-flow project.

Two uses:
  python gen_test.py synth OUT_ROOT [--image photo.jpg]
      Writes 8 synthetic tests with known motion, one folder each.
  python gen_test.py video VIDEO OUT_DIR [--frames 60] [--step 1]
      Extracts 1280x720 PNG frames from a video file.
  python gen_test.py y4m FILE.y4m OUT_DIR [--frames 24]
      Same for an uncompressed 1280x720 .y4m file (e.g. from media.xiph.org).

Every folder gets PNG frames plus frames.txt (streamulator input list).
Synthetic folders also get gt.json with the expected motion.
Motions are given in ORIGINAL pixels; divide by 4 for analysis pixels.
"""
import argparse
import json
import os

import cv2
import numpy as np

W, H = 1280, 720
PAD = 64          # spare border so the picture can be shifted
DS = 4


def imread_rgb(path):
    """Read an image as RGB. Works with non-ASCII Windows paths."""
    img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise IOError("cannot read image: %s" % path)
    return cv2.cvtColor(img, cv2.COLOR_BGR2RGB)


def imwrite_rgb(path, rgb):
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    if not ok:
        raise IOError("cannot encode: %s" % path)
    buf.tofile(path)


def write_sequence(out_dir, frames, gt=None):
    """Write frames as f000.png ..., frames.txt and (optionally) gt.json."""
    os.makedirs(out_dir, exist_ok=True)
    names = []
    for i, fr in enumerate(frames):
        assert fr.shape == (H, W, 3) and fr.dtype == np.uint8
        name = "f%03d.png" % i
        imwrite_rgb(os.path.join(out_dir, name), fr)
        names.append(name)
    with open(os.path.join(out_dir, "frames.txt"), "w") as f:
        for n in names:
            f.write("%s 1\n" % n)
        f.write("- 1\n")              # streamulator: one empty frame to flush
    if gt is not None:
        with open(os.path.join(out_dir, "gt.json"), "w") as f:
            json.dump(gt, f, indent=1)


def smooth_noise(seed=0):
    """Picture with detail at several sizes and no repeating pattern; used when no photo is given."""
    rng = np.random.RandomState(seed)
    shape = (H + 2 * PAD, W + 2 * PAD, 3)
    img = np.zeros(shape, np.float32)
    for sigma, weight in [(1.5, 0.25), (4, 0.3), (12, 0.25), (40, 0.2)]:
        n = cv2.GaussianBlur(rng.rand(*shape).astype(np.float32), (0, 0), sigma)
        img += weight * (n - n.min()) / (n.max() - n.min())
    return np.clip(img * 255, 0, 255).astype(np.uint8)


def load_big(image_path):
    """Source picture, (H+2*PAD, W+2*PAD, 3) RGB."""
    if image_path is None:
        return smooth_noise()
    return cv2.resize(imread_rgb(image_path), (W + 2 * PAD, H + 2 * PAD),
                      interpolation=cv2.INTER_AREA)


def crop(big, dx, dy):
    """Frame in which the content sits (dx, dy) pixels right/down of its home position."""
    assert abs(dx) <= PAD and abs(dy) <= PAD, "shift larger than the spare border"
    return big[PAD - dy:PAD - dy + H, PAD - dx:PAD - dx + W].copy()


def shift_frames(big, motions):
    """motions: per-frame-pair (dx, dy). Returns len(motions)+1 frames."""
    x = y = 0
    frames = [crop(big, 0, 0)]
    for dx, dy in motions:
        x, y = x + dx, y + dy
        frames.append(crop(big, x, y))
    return frames


def global_gt(motions, note):
    return {"type": "global", "note": note,
            "motion_px": [list(m) for m in motions],
            "motion_analysis": [[m[0] / DS, m[1] / DS] for m in motions]}


def make_synth(out_root, image_path=None):
    big = load_big(image_path)
    made = []

    def emit(name, frames, gt):
        write_sequence(os.path.join(out_root, name), frames, gt)
        made.append((name, len(frames)))

    # 12 frames per test; the running sum of the motions must stay within +-PAD
    m = [(4, 0), (-8, 0), (0, 12), (8, -4), (-12, 0), (0, -12), (12, 8), (-4, -4), (8, 0), (0, 8), (-8, -8)]
    emit("shift_basic", shift_frames(big, m), global_gt(m, "direction and sign; every pair is different"))

    m = [(0, 0)] * 11
    emit("static", shift_frames(big, m), global_gt(m, "nothing may be shown"))

    m = [(6, 0)] * 5 + [(-6, 0)] * 5 + [(0, 6)]
    emit("subpixel", shift_frames(big, m), global_gt(m, "1.5 analysis px: 1 or 2 accepted"))

    m = [(16, 0)] * 3 + [(-16, 0)] * 6 + [(16, 0)] * 2
    emit("too_fast", shift_frames(big, m), global_gt(m, "4 analysis px, outside +-3"))

    flat = np.full_like(big, 128)
    m = [(8, 0)] * 5 + [(-8, 0)] * 6
    emit("flat", shift_frames(flat, m), global_gt(m, "no texture: nothing may be shown"))

    # vertical stripes, period 16 px, moved by half a period: +2 and -2 look the same
    xs = np.arange(W + 2 * PAD)
    row = np.where((xs // 8) % 2 == 0, 40, 215).astype(np.uint8)
    stripes = np.repeat(np.tile(row, (H + 2 * PAD, 1))[:, :, None], 3, axis=2)
    emit("stripes", shift_frames(stripes, m), global_gt(m, "repeating pattern: ambiguous"))

    base = crop(big, 0, 0)
    bright = np.clip(base.astype(np.float32) * 1.2, 0, 255).astype(np.uint8)
    m = [(0, 0)] * 11
    emit("brightness", [base, bright] * 6, global_gt(m, "brightness x1.2 on every second frame, no motion"))

    # static background, one 128x128 patch moving 8 px right per frame
    patch = smooth_noise(seed=1)[:128, :128]
    x0, y0, step, n = 320, 256, 8, 12
    frames = []
    for i in range(n):
        fr = base.copy()
        fr[y0:y0 + 128, x0 + i * step:x0 + i * step + 128] = patch
        frames.append(fr)
    emit("box", frames, {"type": "box", "note": "only the patch moves",
                         "box_px": [x0, y0, 128, 128], "step_px": [step, 0],
                         "motion_analysis_inside": [step / DS, 0.0],
                         "motion_analysis_outside": [0.0, 0.0]})
    return made


def extract_video(video_path, out_dir, n_frames=60, step=1):
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise IOError("cannot open video: %s" % video_path)
    fps = cap.get(cv2.CAP_PROP_FPS)
    frames, i = [], 0
    while len(frames) < n_frames:
        ok, bgr = cap.read()
        if not ok:
            break
        if i % step == 0:
            bgr = cv2.resize(bgr, (W, H), interpolation=cv2.INTER_AREA)
            frames.append(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        i += 1
    cap.release()
    write_sequence(out_dir, frames)
    return len(frames), fps


def extract_y4m(path, out_dir, n_frames=24, step=1):
    """Frames from an uncompressed .y4m file (8-bit 4:2:0, 1280x720). A truncated file is fine."""
    with open(path, "rb") as f:
        header = f.readline().decode("ascii", "replace").split()
        w = int([t for t in header if t.startswith("W")][0][1:])
        h = int([t for t in header if t.startswith("H")][0][1:])
        rate = [t for t in header if t.startswith("F")][0][1:]
        if (w, h) != (W, H):
            raise IOError("expected %dx%d, file is %dx%d" % (W, H, w, h))
        size = w * h * 3 // 2
        frames, i = [], 0
        while len(frames) < n_frames:
            if not f.readline().startswith(b"FRAME"):
                break
            buf = f.read(size)
            if len(buf) < size:
                break
            if i % step == 0:
                yuv = np.frombuffer(buf, np.uint8).reshape(h * 3 // 2, w)
                frames.append(cv2.cvtColor(yuv, cv2.COLOR_YUV2RGB_I420))
            i += 1
    write_sequence(out_dir, frames)
    return len(frames), rate


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.required = True
    s = sub.add_parser("synth", help="synthetic tests with known motion")
    s.add_argument("out_root")
    s.add_argument("--image", help="a detailed photo; default is a built-in smooth-noise picture")
    v = sub.add_parser("video", help="extract 720p frames from a video")
    v.add_argument("video")
    v.add_argument("out_dir")
    v.add_argument("--frames", type=int, default=60)
    v.add_argument("--step", type=int, default=1, help="keep every step-th frame")
    y = sub.add_parser("y4m", help="extract frames from an uncompressed 1280x720 .y4m file")
    y.add_argument("y4m")
    y.add_argument("out_dir")
    y.add_argument("--frames", type=int, default=24)
    y.add_argument("--step", type=int, default=1)
    a = ap.parse_args()
    if a.cmd == "y4m":
        n, rate = extract_y4m(a.y4m, a.out_dir, a.frames, a.step)
        print("%d frames written, source rate %s fps" % (n, rate))
    elif a.cmd == "synth":
        for name, n in make_synth(a.out_root, a.image):
            print("%-12s %d frames" % (name, n))
    else:
        n, fps = extract_video(a.video, a.out_dir, a.frames, a.step)
        print("%d frames written, source video %.1f fps" % (n, fps))


if __name__ == "__main__":
    main()

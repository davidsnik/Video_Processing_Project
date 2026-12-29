"""Live view of the block-matching results.

Reads motion snapshots from the hardware in a loop, filters the vectors (flow_filters.py),
draws arrows over a copy of the video and shows the result. It also reports how many
snapshots per second Python gets and where the time goes.

The same code runs
  on the board:  run_live(overlay.video.block_matching_0, hdmi_in, ...)   (see Live_Demo.ipynb)
  on a PC:       python live_view.py [--video CLIP.mp4]   (sim_matcher.py plays the hardware)

Drawn per 32 x 32 block, as in demo_arrows.py:
  yellow arrow  shown moving vector (length = motion x gain)
  blue dot      shown (0,0): reliably not moving
  nothing       not trusted, or removed by a filter

Needs NumPy and OpenCV or Pillow. Python 3.6 or later. On the board it also needs of_ref.py
and flow_filters.py next to it.
"""
import os
import time

import numpy as np

from flow_filters import DisplayFilter, moving
from of_ref import (HLS_CONFIG_OFFSET, HLS_CONTROL_CUSTOM_CONFIG, HLS_CONTROL_RESET, HLS_CONTROL_RUN, R,
                    decode_snapshot, pack_settings)

FRAME_WIDTH, FRAME_HEIGHT = 1280, 720
BLOCK_ROWS, BLOCK_COLS = 22, 40
VIDEO_BLOCK = 32                # one block covers 32 x 32 video pixels
UNIT = 4                        # one vector unit = 4 video pixels
SNAPSHOT_WORDS = 2 + BLOCK_ROWS * BLOCK_COLS
CONTROL_OFFSET = 0x10
REQUEST_OFFSET = 0x18
COMPLETED_OFFSET = 0x20
CONFIG_OFFSET = HLS_CONFIG_OFFSET
SNAPSHOT_OFFSET = 0x1000
PUBLISH_PHASE = 595774 / 921600.0     # a snapshot is complete this far into a frame (C simulation)

try:
    import cv2
except ImportError:             # Pillow is used instead
    cv2 = None


# ---- start on the board ---------------------------------------------------------------------
BITSTREAMS = (("arrows_trial.bit", "../flow_overlay/trial_bitstream"),    # block_matching and flow_overlay
              ("block_matching.bit", "../block_matching/build"))          # the team's: block_matching only


def find_bitstream(name=None):
    """Path of a chip file that lies beside this file or at its place in the repository.

    name: "arrows_trial.bit" or "block_matching.bit"; default: the first of them that is found."""
    here = os.path.dirname(os.path.abspath(__file__))
    for known, folder in BITSTREAMS:
        for place in (here, os.path.join(here, folder)):
            path = os.path.normpath(os.path.join(place, known))
            if name in (None, known) and os.path.exists(path):
                if not os.path.exists(path[:-4] + ".hwh"):
                    raise IOError("%s.hwh is missing beside the .bit file" % path[:-4])
                return path
    raise IOError("chip file %s not found: copy the whole folder 4-video_processing_project to the board"
                  % (name or BITSTREAMS[0][0]))


def start_video(overlay, pixelformat=None):
    """HDMI input -> monitor, matching on. Returns matcher, hdmi_in, hdmi_out.

    pixelformat: PIXEL_RGBA on the board, both blocks need 4 bytes per pixel; None for the emulator."""
    hdmi_in, hdmi_out = overlay.video.hdmi_in, overlay.video.hdmi_out
    matcher = overlay.video.block_matching_0
    matcher.write(REQUEST_OFFSET, 0)
    matcher.write(CONTROL_OFFSET, 0)
    hdmi_in.configure(pixelformat)                  # waits up to 60 s for a source (PYNQ v2.5)
    mode = hdmi_in.mode
    if (mode.width, mode.height) != (FRAME_WIDTH, FRAME_HEIGHT):
        hdmi_in.close()
        raise ValueError("the HDMI source sends %d x %d: set it to 1280 x 720 at 60 Hz" % (mode.width, mode.height))
    hdmi_out.configure(mode, pixelformat)
    hdmi_in.start()
    hdmi_out.start()
    hdmi_in.tie(hdmi_out)                           # the monitor shows the input directly
    start_matching(matcher)
    return matcher, hdmi_in, hdmi_out


# ---- control of the matcher ---------------------------------------------------------------
def start_matching(matcher):
    """Run bit on, reset off. The first result needs two complete frames after this."""
    control = matcher.read(CONTROL_OFFSET)
    matcher.write(CONTROL_OFFSET, (control & ~HLS_CONTROL_RESET) | HLS_CONTROL_RUN)


def stop_matching(matcher):
    matcher.write(REQUEST_OFFSET, 0)
    control = matcher.read(CONTROL_OFFSET)
    matcher.write(CONTROL_OFFSET, control & ~(HLS_CONTROL_RUN | HLS_CONTROL_RESET))


def configure(matcher, min_contrast=16, min_gap=64, max_mean_sad=24, radius=R):
    """Write the four settings and select them. They apply from the next frame start."""
    matcher.write(CONFIG_OFFSET, pack_settings(min_contrast, min_gap, max_mean_sad, radius))
    matcher.write(CONTROL_OFFSET, matcher.read(CONTROL_OFFSET) | HLS_CONTROL_CUSTOM_CONFIG)


def use_defaults(matcher):
    """Back to the built-in settings (contrast 16, gap 64, mean SAD 24, radius 3)."""
    matcher.write(CONTROL_OFFSET, matcher.read(CONTROL_OFFSET) & ~HLS_CONTROL_CUSTOM_CONFIG)


class MotionReader:
    """Asks for a snapshot, waits until it is complete and copies it.

    Same steps as read_motion() in Block_Matching.ipynb: write a new non-zero request ID,
    wait until completed_id shows the same ID, copy the 882 words, check that the IDs did
    not change during the copy.
    now, sleep: clock functions; default time.perf_counter and time.sleep. The tests pass the
    emulator's clock (SimMatcher.now, SimMatcher.sleep).
    """

    def __init__(self, matcher, timeout=2.0, poll=0.0005, now=None, sleep=None):
        self.matcher = matcher
        self.timeout = timeout
        self.poll = poll
        self.now = time.perf_counter if now is None else now
        self.sleep = time.sleep if sleep is None else sleep
        self.count = 0
        self.wait_s = 0.0
        self.copy_s = 0.0
        self.done_time = None           # when the last snapshot was seen complete (clock of `now`)
        self.first = None               # (time, newer frame ID) of the first and the last snapshot
        self.last = None

    def ask(self):
        """Writes a new request and returns its ID, for read(token). read() alone does both."""
        m = self.matcher
        token = ((m.read(REQUEST_OFFSET) + 1) & 0xFFFFFFFF) or 1
        if token == m.read(COMPLETED_OFFSET):
            token = ((token + 1) & 0xFFFFFFFF) or 1
        m.write(REQUEST_OFFSET, token)
        return token

    def read(self, token=None):
        """Returns older_id, newer_id, dx, dy, trusted (22 x 40 arrays)."""
        m = self.matcher
        t0 = self.now()
        token = self.ask() if token is None else token
        done = False
        try:
            while m.read(COMPLETED_OFFSET) != token:
                if self.now() - t0 > self.timeout:
                    raise TimeoutError("no snapshot within %.1f s: is 1280x720 video arriving and is "
                                       "matching switched on?" % self.timeout)
                self.sleep(self.poll)
            t1 = self.now()
            start = SNAPSHOT_OFFSET // 4
            words = np.array(m.mmio.array[start:start + SNAPSHOT_WORDS], dtype=np.uint32, copy=True)
            if m.read(REQUEST_OFFSET) != token or m.read(COMPLETED_OFFSET) != token:
                raise RuntimeError("the request changed while the snapshot was copied")
            t2 = self.now()
            done = True
        finally:
            if not done and m.read(REQUEST_OFFSET) == token:
                m.write(REQUEST_OFFSET, 0)          # do not leave a request behind
        if (int(words[1]) - int(words[0])) & 0xFFFFFFFF != 1:
            raise ValueError("snapshot frame IDs %d, %d are not consecutive" % (words[0], words[1]))
        if (words[2:] >> 17).any():
            raise ValueError("unexpected bits in the snapshot: does the bitstream match this code?")
        older, newer, dx, dy, trusted = decode_snapshot(words)
        self.count += 1
        self.wait_s += t1 - t0
        self.copy_s += t2 - t1
        self.done_time = t1
        self.last = (t1, newer)
        if self.first is None:
            self.first = self.last
        return older, newer, dx, dy, trusted

    def wait_for_other_pairs(self, fps=60.0):
        """Call after a snapshot of two identical frames, before asking again.

        A source with half the frame rate of the HDMI output shows every picture twice, so
        the frame pairs alternate between identical and different. This waits, if needed, so
        that the next request compares a pair that starts an odd number of frames later.
        Timing: the snapshot was complete 65% into a frame; a request is taken at the next
        frame start. So a request written within the same frame, or two frames later, works.
        """
        phase = PUBLISH_PHASE + (self.now() - self.done_time) * fps      # frames since that frame started
        if phase % 2.0 > 0.8:                                            # too late for this frame
            self.sleep((2.1 - phase % 2.0) / fps)

    def cancel(self):
        self.matcher.write(REQUEST_OFFSET, 0)


# ---- drawing --------------------------------------------------------------------------------
ARROW_RGB = (255, 255, 0)
OUTLINE_RGB = (0, 0, 0)
DOT_RGB = (0, 140, 255)


def draw_motion(image, dx, dy, shown, gain=4.0, dots=True, use_cv2=None):
    """Draws the shown vectors on `image` in place and returns it.

    image: uint8 array, height x width x 3 (RGB) or x 4 (RGBA), any size with the 16:9 shape of
    the video; the block grid is scaled to it. gain: arrow length = motion x gain.
    """
    h, w = image.shape[:2]
    sx, sy = w / float(FRAME_WIDTH), h / float(FRAME_HEIGHT)
    thick = max(1, int(round(2 * sx)))
    radius = max(1, int(round(2.5 * sx)))
    rows, cols = np.nonzero(shown)
    use_cv2 = (cv2 is not None) if use_cv2 is None else use_cv2
    alpha = (255,) if image.shape[2] == 4 else ()
    if use_cv2:
        for r, c in zip(rows.tolist(), cols.tolist()):
            cx = int(round((c + 0.5) * VIDEO_BLOCK * sx))
            cy = int(round((r + 0.5) * VIDEO_BLOCK * sy))
            u, v = int(dx[r, c]), int(dy[r, c])
            if u == 0 and v == 0:
                if dots:
                    cv2.circle(image, (cx, cy), radius, DOT_RGB + alpha, -1, cv2.LINE_AA)
            else:
                tip = (int(round(cx + gain * UNIT * u * sx)), int(round(cy + gain * UNIT * v * sy)))
                cv2.arrowedLine(image, (cx, cy), tip, OUTLINE_RGB + alpha, thick + 2, cv2.LINE_AA, tipLength=0.3)
                cv2.arrowedLine(image, (cx, cy), tip, ARROW_RGB + alpha, thick, cv2.LINE_AA, tipLength=0.3)
        return image
    from PIL import Image, ImageDraw
    pil = Image.fromarray(image[:, :, :3])
    draw = ImageDraw.Draw(pil)
    for r, c in zip(rows.tolist(), cols.tolist()):
        cx, cy = (c + 0.5) * VIDEO_BLOCK * sx, (r + 0.5) * VIDEO_BLOCK * sy
        u, v = int(dx[r, c]), int(dy[r, c])
        if u == 0 and v == 0:
            if dots:
                draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=DOT_RGB)
            continue
        ex, ey = gain * UNIT * u * sx, gain * UNIT * v * sy
        tx, ty = cx + ex, cy + ey
        # arrow head: two short lines turned 25 degrees from the shaft
        head = []
        for turn in (0.436, -0.436):
            co, si = np.cos(turn), np.sin(turn)
            head.append((tx - 0.3 * (ex * co - ey * si), ty - 0.3 * (ex * si + ey * co)))
        for colour, width in ((OUTLINE_RGB, thick + 2), (ARROW_RGB, thick)):
            draw.line([(cx, cy), (tx, ty)], fill=colour, width=width)
            for hx, hy in head:
                draw.line([(tx, ty), (hx, hy)], fill=colour, width=width)
    image[:, :, :3] = np.asarray(pil)
    return image


# ---- ways to show a picture -----------------------------------------------------------------
def encode_jpeg(rgb, quality=70):
    if cv2 is not None:
        ok, buf = cv2.imencode(".jpg", np.ascontiguousarray(rgb[:, :, 2::-1]), [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise IOError("JPEG encoding failed")
        return buf.tobytes()
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(rgb[:, :, :3])).save(out, "JPEG", quality=quality)
    return out.getvalue()


class NotebookDisplay:
    """Shows the pictures in the notebook cell, replacing the previous one."""

    def __init__(self, quality=70):
        from IPython.display import Image, clear_output, display
        self._image, self._clear, self._display = Image, clear_output, display
        self.quality = quality
        self._handle = None

    def show(self, rgb):
        picture = self._image(data=encode_jpeg(rgb, self.quality), format="jpeg")
        if self._handle is None:
            try:
                self._handle = self._display(picture, display_id=True)
            except TypeError:                   # very old IPython: no display_id
                self._handle = False
        if self._handle:
            self._handle.update(picture)
        elif self._handle is False:
            self._clear(wait=True)
            self._display(picture)

    def close(self):
        pass


class WindowDisplay:
    """A desktop window (PC only, needs OpenCV). Esc or q stops the loop."""

    def __init__(self, title="block matching: live view"):
        if cv2 is None:
            raise RuntimeError("the window display needs OpenCV")
        self.title = title

    def show(self, rgb):
        cv2.imshow(self.title, np.ascontiguousarray(rgb[:, :, 2::-1]))
        if cv2.waitKey(1) & 0xFF in (27, ord("q")):
            raise KeyboardInterrupt

    def close(self):
        cv2.destroyAllWindows()


class FileDisplay:
    """Saves every `every`-th picture as a JPEG in `folder` (to look at the result without a screen)."""

    def __init__(self, folder, every=10, quality=85):
        os.makedirs(folder, exist_ok=True)
        self.folder, self.every, self.quality = folder, every, quality
        self._n = 0
        self.saved = []

    def show(self, rgb):
        if self._n % self.every == 0:
            path = os.path.join(self.folder, "view_%04d.jpg" % self._n)
            with open(path, "wb") as f:
                f.write(encode_jpeg(rgb, self.quality))
            self.saved.append(path)
        self._n += 1

    def close(self):
        pass


class NullDisplay:
    def show(self, rgb):
        pass

    def close(self):
        pass


def free_frame(frame):
    """Give a frame from hdmi_in.readframe() back to the video driver."""
    free = getattr(frame, "freebuffer", None)
    if free is not None:
        free()


STAGES = ["wait", "copy", "filter", "grab", "draw", "show"]


def run_live(matcher, hdmi_in=None, hdmi_out=None, seconds=20.0, display="notebook", width=640,
             display_filter=None, gain=4.0, retry_static=True, max_rate=None, max_updates=None,
             reader=None, quiet=False, flush_frames=0, fps=60.0):
    """Reads, filters, draws and shows snapshots until `seconds` have passed. Returns statistics.

    matcher         overlay.video.block_matching_0 (or a SimMatcher)
    hdmi_in         if given, every picture is drawn over a frame taken with hdmi_in.readframe()
                    right after the snapshot; without it the arrows are drawn on black.
                    Which frame that is: a snapshot asked for while frame j arrives holds the
                    motion from frame j-1 to frame j and is complete about 65% into frame j+1.
                    The PYNQ video driver then hands out the frame two before the one arriving
                    (4 frame buffers), i.e. frame j-1 or, if the call comes after the next frame
                    start, frame j: one of the two frames the vectors belong to. This follows
                    from the driver source and block_matching.hwh; it is not yet checked on a board.
    flush_frames    read and drop this many frames before the one that is used (each costs up to
                    one frame period). Try 1 on the board if the arrows run ahead of the picture.
    display         "notebook"  picture in the notebook cell, `width` pixels wide (640 or 320 or 1280)
                    "window"    desktop window (PC)
                    "hdmi"      draw on the full frame and send it to hdmi_out: the monitor shows
                                video with arrows at the speed of this loop instead of 60 frames/s.
                                The direct connection hdmi_in -> hdmi_out is restored at the end.
                    "none"      nothing is drawn: measures the snapshot rate alone
                    a flow_overlay.FlowOverlay: the hardware draws the arrows into the 60 frames/s
                                video on the monitor, Python only sends it the filtered vectors.
                                The arrows are switched off at the end.
                    or an object with show(rgb) and close()
    display_filter  a flow_filters.DisplayFilter; default: rim and neighbour filters on
    retry_static    if a snapshot shows no motion, take another one before drawing, until one
                    shows motion or starts an odd number of frames later (at most 3 more).
                    A 30 frames/s source on a 60 Hz output repeats every frame, so every second
                    pair of frames is identical and shows no motion; this skips those pairs.
    fps             frame rate of the HDMI signal (used only to time those repeats)
    max_rate        upper limit of updates per second (None = as fast as possible)
    max_updates     stop after this many updates (None = time limit only)
    Stop early with the notebook's stop button (KeyboardInterrupt); the request is cancelled.
    """
    if display == "hdmi" and (hdmi_in is None or hdmi_out is None):
        raise ValueError("display='hdmi' needs hdmi_in and hdmi_out")
    if FRAME_WIDTH % width:
        raise ValueError("width must divide 1280 (for example 1280, 640 or 320)")
    step = FRAME_WIDTH // width
    if display == "notebook":
        screen = NotebookDisplay()
    elif display == "window":
        screen = WindowDisplay()
    elif display in ("none", "hdmi"):
        screen = NullDisplay()
    else:
        screen = display
    hardware_draws = hasattr(screen, "show_motion")
    drawing = display != "none" and not hardware_draws
    filt = DisplayFilter() if display_filter is None else display_filter
    reader = MotionReader(matcher) if reader is None else reader
    t = dict.fromkeys(STAGES, 0.0)
    count0, wait0, copy0 = reader.count, reader.wait_s, reader.copy_s
    updates = retries = with_motion = arrows = dots = 0
    mark_first = None
    black = np.zeros((FRAME_HEIGHT // step, width, 3), np.uint8)
    if drawing and hdmi_in is not None:
        free_frame(hdmi_in.readframe())           # the driver may hand out an old frame after a pause
    started = time.perf_counter()
    try:
        while True:
            loop_start = time.perf_counter()
            if loop_start - started >= seconds or (max_updates is not None and updates >= max_updates):
                break
            older, newer, dx, dy, trusted = reader.read()
            if mark_first is None:
                mark_first = reader.last
            a = time.perf_counter()
            shown = filt(dx, dy, trusted)
            mov = moving(dx, dy, shown)
            t["filter"] += time.perf_counter() - a
            first_older = older
            tries = 0
            while retry_static and not mov.any() and tries < 3:
                reader.wait_for_other_pairs(fps)
                older, newer, dx, dy, trusted = reader.read()
                a = time.perf_counter()
                shown = filt(dx, dy, trusted)
                mov = moving(dx, dy, shown)
                t["filter"] += time.perf_counter() - a
                tries += 1
                retries += 1
                if (older - first_older) & 1:
                    break                       # the other half of a repeated-frame source was seen
            if drawing:
                a = time.perf_counter()
                if hdmi_in is not None:
                    for _ in range(flush_frames):
                        free_frame(hdmi_in.readframe())
                if display == "hdmi":
                    picture = hdmi_in.readframe()
                elif hdmi_in is not None:
                    frame = hdmi_in.readframe()
                    picture = np.ascontiguousarray(frame[::step, ::step, :3])
                    free_frame(frame)
                else:
                    picture = black.copy()
                b = time.perf_counter()
                draw_motion(picture, dx, dy, shown, gain)
                c = time.perf_counter()
                if display == "hdmi":
                    hdmi_out.writeframe(picture)
                else:
                    screen.show(picture)
                d = time.perf_counter()
                t["grab"] += b - a
                t["draw"] += c - b
                t["show"] += d - c
            elif hardware_draws:
                a = time.perf_counter()
                screen.show_motion(dx, dy, shown)
                t["show"] += time.perf_counter() - a
            updates += 1
            with_motion += bool(mov.any())
            arrows += int(mov.sum())
            dots += int((shown & ~mov).sum())
            if max_rate:
                spare = 1.0 / max_rate - (time.perf_counter() - loop_start)
                if spare > 0:
                    time.sleep(spare)
    except KeyboardInterrupt:
        pass
    finally:
        elapsed = time.perf_counter() - started
        try:
            reader.cancel()
        finally:
            if display == "hdmi":
                hdmi_in.tie(hdmi_out)           # back to the direct 60 frames/s connection
            screen.close()
    t["wait"] = reader.wait_s - wait0
    t["copy"] = reader.copy_s - copy0
    snapshots = reader.count - count0
    n = max(updates, 1)
    frames_passed = time_passed = 0
    if mark_first is not None:
        frames_passed = (reader.last[1] - mark_first[1]) & 0xFFFFFFFF
        time_passed = reader.last[0] - mark_first[0]
    stats = {
        "updates": updates,
        "seconds": elapsed,
        "updates_per_s": updates / elapsed if elapsed > 0 else 0.0,
        "snapshots": snapshots,
        "extra_snapshots": retries,
        "frames_per_snapshot": frames_passed / float(snapshots - 1) if snapshots > 1 else float("nan"),
        "video_fps_from_ids": frames_passed / time_passed if time_passed > 0 else float("nan"),
        "updates_with_motion": with_motion / float(n),
        "arrows_per_update": arrows / float(n),
        "dots_per_update": dots / float(n),
        "ms": dict((k, 1000.0 * t[k] / n) for k in STAGES),
    }
    if not quiet:
        print(format_stats(stats))
    return stats


def format_stats(s):
    lines = ["%d updates in %.1f s = %.1f per second (%d snapshots read, %d of them repeats after a still one)"
             % (s["updates"], s["seconds"], s["updates_per_s"], s["snapshots"], s["extra_snapshots"]),
             "video frames per snapshot: %.2f (1 = a snapshot of every frame pair); "
             "frame rate from the frame IDs: %.1f per second" % (s["frames_per_snapshot"], s["video_fps_from_ids"]),
             "time per update in ms: " + ", ".join("%s %.1f" % (k, s["ms"][k]) for k in STAGES),
             "updates with motion: %.0f%%; arrows per update: %.1f; dots per update: %.1f (of 880 blocks)"
             % (100 * s["updates_with_motion"], s["arrows_per_update"], s["dots_per_update"])]
    return "\n".join(lines)


# ---- PC entry point -------------------------------------------------------------------------
def _emulated_monitor(ip):
    """FlowOverlay on the emulator, plus a window with the picture the monitor would show."""
    from flow_overlay import FlowOverlay

    class Monitor(FlowOverlay):
        window = WindowDisplay("monitor: arrows drawn by the FPGA (emulated)")

        def show_motion(self, dx, dy, shown):
            FlowOverlay.show_motion(self, dx, dy, shown)
            self.wait_until_used()
            self.window.show(self.ip.monitor())

        def close(self):
            self.hide()
            self.window.close()

    return Monitor(ip)


def main():
    import argparse
    from sim_matcher import FrameSource, SimOverlay
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", help="1280x720 video file; default: the built-in test scene")
    ap.add_argument("--folder", help="folder of 1280x720 PNG frames")
    ap.add_argument("--start", type=int, default=0, help="first frame of the video")
    ap.add_argument("--frames", type=int, default=300, help="frames to load from the video")
    ap.add_argument("--repeat", type=int, default=1, help="2 = a 30 frames/s source shown at 60 Hz")
    ap.add_argument("--seconds", type=float, default=15.0)
    ap.add_argument("--display", default="window", choices=["window", "none", "files", "hdmi", "overlay"],
                    help="overlay = the monitor picture when the FPGA draws the arrows")
    ap.add_argument("--out", default="live_view_out", help="folder for --display files")
    ap.add_argument("--width", type=int, default=640)
    ap.add_argument("--gain", type=float, default=4.0)
    ap.add_argument("--no-rim", action="store_true", help="switch the rim filter off")
    ap.add_argument("--no-neighbours", action="store_true", help="switch the neighbour filter off")
    ap.add_argument("--temporal", action="store_true", help="switch the temporal filter on")
    ap.add_argument("--no-retry", action="store_true", help="do not take a second snapshot when nothing moves")
    ap.add_argument("--settings", type=int, nargs=4, metavar=("CONTRAST", "GAP", "MEAN_SAD", "RADIUS"),
                    help="custom hardware settings; default: the built-in ones")
    a = ap.parse_args()
    if a.video:
        source = FrameSource.from_video(a.video, a.start, a.frames)
    elif a.folder:
        source = FrameSource.from_folder(a.folder, keep="jpeg")
    else:
        source = FrameSource.synthetic()
    overlay = SimOverlay(source, repeat=a.repeat)
    matcher = overlay.video.block_matching_0
    matcher.warm_up(*(a.settings or ()))
    hdmi_in, hdmi_out = overlay.video.hdmi_in, overlay.video.hdmi_out
    hdmi_in.tie(hdmi_out)
    start_matching(matcher)
    radius = R
    if a.settings:
        configure(matcher, *a.settings)
        radius = a.settings[3]
    filt = DisplayFilter(rim=not a.no_rim, neighbours=not a.no_neighbours, temporal=a.temporal, radius=radius)
    display = FileDisplay(a.out) if a.display == "files" else a.display
    if a.display == "overlay":
        display = _emulated_monitor(overlay.video.flow_overlay_0)
    run_live(matcher, hdmi_in, hdmi_out, seconds=a.seconds, display=display, width=a.width,
             display_filter=filt, gain=a.gain, retry_static=not a.no_retry)
    stop_matching(matcher)


if __name__ == "__main__":
    main()

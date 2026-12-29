"""Register-level emulator of the block_matching IP, to develop and test board code on a PC.

On the board, Block_Matching.ipynb talks to the hardware through
    matcher = overlay.video.block_matching_0
    matcher.read(offset), matcher.write(offset, value), matcher.mmio.array[...]
SimMatcher offers the same three things and answers like the hardware would, using
of_ref.py (rules="hls") to compute the vectors. SimOverlay adds stand-ins for
overlay.video.hdmi_in / hdmi_out, so notebook code runs unchanged:

    from sim_matcher import SimOverlay, FrameSource
    overlay = SimOverlay(FrameSource.synthetic())        # or .from_video("clip.mp4")
    matcher = overlay.video.block_matching_0

SimMatcher emulates, checked against block_matching.cpp (commit 417b049) in C simulation with
hls_check/trace_tb.cpp + compare_trace.py:
  - control (run, reset, custom config), request_id, completed_id, config_word
  - a request is accepted at a frame start that has two complete earlier frames; a request
    accepted at the start of frame k gives the vectors of frames k-2 -> k-1
  - settings are taken at the frame start
  - the 880 vectors are written one block at a time while frame k arrives, then the two
    frame IDs, then completed_id: a read that comes too early sees a mix of old and new
  - request 0 cancels; another request ID replaces the one in progress and waits for the
    next frame start; a finished result stays until a new request is accepted
  - reset or run = 0 empties the history: the next result needs two new frames

Not emulated: malformed frames (wrong size), a stalled video stream, AXI-Lite timing.
Time inside a frame is counted in pixels and ignores the blanking interval, so in
real-time mode a result is ready about 65% into the frame period.

SimFlowOverlay does the same for overlay.video.flow_overlay_0, the block in ../flow_overlay that
draws the arrows; its monitor() returns the picture the monitor would show.

Clock: clock="wall" follows real time at `fps` frames per second (default).
clock="manual" only moves when goto() or advance() is called (used by the tests).
"""
import time
import types

import numpy as np

from of_ref import HLS_CONFIDENT_BIT, flow_hls, pack_settings, to_gray, unpack_settings
from overlay_model import draw as draw_arrows

FRAME_WIDTH, FRAME_HEIGHT = 1280, 720
FRAME_PIXELS = FRAME_WIDTH * FRAME_HEIGHT
BLOCK_ROWS, BLOCK_COLS = 22, 40
BLOCK_COUNT = BLOCK_ROWS * BLOCK_COLS
SNAPSHOT_WORDS = 2 + BLOCK_COUNT

CONTROL_OFFSET = 0x10
REQUEST_OFFSET = 0x18
COMPLETED_OFFSET = 0x20
CONFIG_OFFSET = 0x28
SNAPSHOT_OFFSET = 0x1000
ADDRESS_RANGE = 0x2000
CONTROL_RUN = 1
CONTROL_RESET = 2
CONTROL_CUSTOM_CONFIG = 4

# Pixel number inside a frame (first pixel = 0) at which each result becomes visible.
# The hardware spends 677 steps per block, one step per pixel after the first pixel.
STEPS_PER_BLOCK = 677                                    # block i is stored at pixel 677 * (i + 1)
OLDER_ID_PIXEL = BLOCK_COUNT * STEPS_PER_BLOCK + 1       # 595761
NEWER_ID_PIXEL = BLOCK_COUNT * STEPS_PER_BLOCK + 2       # 595762
PUBLISH_PIXEL = BLOCK_COUNT * STEPS_PER_BLOCK + 14       # 595774: completed_id = request_id


def _jpeg_encode(rgb, quality=90):
    try:
        import cv2
        ok, buf = cv2.imencode(".jpg", rgb[:, :, ::-1], [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise IOError("JPEG encoding failed")
        return buf.tobytes()
    except ImportError:
        import io
        from PIL import Image
        out = io.BytesIO()
        Image.fromarray(rgb).save(out, "JPEG", quality=quality)
        return out.getvalue()


def _jpeg_decode(data):
    try:
        import cv2
        return np.ascontiguousarray(cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1])
    except ImportError:
        import io
        from PIL import Image
        return np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))


class FrameSource:
    """The frames the emulated HDMI input shows, in order, repeating after the last one.

    Every frame is 1280x720 RGB. keep="raw" stores the frames as they are (exact, 2.8 MB each);
    keep="jpeg" stores a JPEG for display plus the exact 320x180 grey image the matcher uses,
    so the vectors are exact either way.
    """

    def __init__(self, keep="raw"):
        if keep not in ("raw", "jpeg"):
            raise ValueError("keep must be 'raw' or 'jpeg'")
        self.keep = keep
        self._small = []
        self._full = []

    def add(self, rgb):
        rgb = np.asarray(rgb)
        if rgb.shape != (FRAME_HEIGHT, FRAME_WIDTH, 3) or rgb.dtype != np.uint8:
            raise ValueError("frames must be 1280x720 RGB uint8, got %s %s" % (rgb.shape, rgb.dtype))
        # every 4th pixel first, then grey: same result as subsample(to_gray(rgb)), 16x less work
        self._small.append(to_gray(np.ascontiguousarray(rgb[::4, ::4])))
        self._full.append(rgb.copy() if self.keep == "raw" else _jpeg_encode(rgb))

    def __len__(self):
        return len(self._small)

    def small(self, i):
        """320x180 grey image of frame i: exactly what the hardware stores."""
        return self._small[i % len(self._small)]

    def rgb(self, i):
        """Frame i for display."""
        full = self._full[i % len(self._full)]
        return full if self.keep == "raw" else _jpeg_decode(full)

    @classmethod
    def from_arrays(cls, frames, keep="raw"):
        src = cls(keep)
        for f in frames:
            src.add(f)
        return src

    @classmethod
    def from_files(cls, paths, keep="raw"):
        from gen_test import imread_rgb
        return cls.from_arrays((imread_rgb(p) for p in paths), keep)

    @classmethod
    def from_folder(cls, folder, keep="raw", limit=None):
        import glob
        import os
        paths = sorted(glob.glob(os.path.join(folder, "*.png")))[:limit]
        if not paths:
            raise IOError("no PNG frames in %s" % folder)
        return cls.from_files(paths, keep)

    @classmethod
    def from_video(cls, path, start=0, frames=300, keep="jpeg"):
        """Consecutive frames of a video file (needs OpenCV). Other sizes are resized to 1280x720."""
        import cv2
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            raise IOError("cannot open video: %s" % path)
        cap.set(cv2.CAP_PROP_POS_FRAMES, start)
        src = cls(keep)
        for _ in range(frames):
            ok, bgr = cap.read()
            if not ok:
                break
            if bgr.shape[:2] != (FRAME_HEIGHT, FRAME_WIDTH):
                bgr = cv2.resize(bgr, (FRAME_WIDTH, FRAME_HEIGHT), interpolation=cv2.INTER_AREA)
            src.add(np.ascontiguousarray(bgr[:, :, ::-1]))
        cap.release()
        if len(src) < 3:
            raise IOError("fewer than 3 frames read from %s" % path)
        return src

    @classmethod
    def synthetic(cls, keep="jpeg", seed=0):
        """Built-in test scene, no files needed: 90 frames that repeat without a jump.

        A still textured background, a 256x256 square that moves 8 video pixels (2 vector units)
        per frame around a rectangle, and a 160x160 square that moves 4 pixels (1 unit) per
        frame left and right. expected_motion(i) gives the motion of both squares.
        """
        rng = np.random.RandomState(seed)

        def texture(h, w, low, high, tint):
            # 16-pixel grey tiles between `low` and `high`, tinted: every 32 x 32 block has contrast
            t = rng.randint(low, high, (h // 16 + 1, w // 16 + 1, 1)).astype(np.float32) * np.array(tint, np.float32)
            return np.repeat(np.repeat(t.astype(np.uint8), 16, axis=0), 16, axis=1)[:h, :w]

        background = texture(FRAME_HEIGHT, FRAME_WIDTH, 50, 130, (1.0, 1.0, 1.0))
        big = texture(256, 256, 120, 256, (1.0, 0.55, 0.35))
        little = texture(160, 160, 120, 256, (0.4, 0.75, 1.0))
        src = cls(keep)
        for i in range(90):
            (bx, by), (lx, ly) = cls._synthetic_positions(i)
            frame = background.copy()
            frame[by:by + 256, bx:bx + 256] = big
            frame[ly:ly + 160, lx:lx + 160] = little
            src.add(frame)
        return src

    @staticmethod
    def _synthetic_positions(i):
        i %= 90
        if i < 30:
            big = (128 + 8 * i, 96)
        elif i < 45:
            big = (368, 96 + 8 * (i - 30))
        elif i < 75:
            big = (368 - 8 * (i - 45), 216)
        else:
            big = (128, 216 - 8 * (i - 75))
        little = (800 + 4 * i, 480) if i < 45 else (980 - 4 * (i - 45), 480)
        return big, little

    @classmethod
    def expected_motion(cls, i):
        """Synthetic scene: motion of the two squares from frame i to frame i+1, in vector units."""
        (b0, l0), (b1, l1) = cls._synthetic_positions(i), cls._synthetic_positions(i + 1)
        return ((b1[0] - b0[0]) // 4, (b1[1] - b0[1]) // 4), ((l1[0] - l0[0]) // 4, (l1[1] - l0[1]) // 4)


class _SimMMIO:
    """Stands in for matcher.mmio: .array is the IP's address space as 32-bit words."""

    def __init__(self, sim):
        self._sim = sim

    @property
    def array(self):
        self._sim._sync()
        return self._sim._mem

    def read(self, offset):
        return self._sim.read(offset)

    def write(self, offset, value):
        self._sim.write(offset, value)


class SimMatcher:
    """Emulates overlay.video.block_matching_0. See the module text for what is covered.

    source  FrameSource
    fps     frame rate of the emulated HDMI input (wall clock only)
    clock   "wall" or "manual"
    repeat  show every source frame this many times: repeat=2 is what a 30 frames/s camera
            picture looks like on a 60 Hz HDMI output (every second pair of frames is identical)
    """

    def __init__(self, source, fps=60.0, clock="wall", repeat=1):
        if len(source) < 1:
            raise ValueError("the frame source is empty")
        if clock not in ("wall", "manual"):
            raise ValueError("clock must be 'wall' or 'manual'")
        self.source = source
        self.fps = float(fps)
        self.clock = clock
        self.repeat = int(repeat)
        self.mmio = _SimMMIO(self)
        self.maps_computed = 0            # maps handed to the snapshot RAM
        self._cache = {}                  # (older source frame, newer source frame, settings) -> words
        # registers written by software
        self._control = 0
        self._request = 0
        self._config = 0
        # hardware state
        self._mem = np.zeros(ADDRESS_RANGE // 4, np.uint32)
        self._history = 0
        self._frame_run = False
        self._had_frame = False
        self._active = 0
        self._published = 0
        self._saving = False
        self._new_words = None
        self._new_ids = (0, 0)
        # time, in pixels since the first frame started; pixels before _t have been processed
        self._t = 0
        self._target = 0
        self._t0 = time.monotonic()

    # ---- the interface of the real IP ------------------------------------------------
    def read(self, offset):
        self._sync()
        if offset % 4 or not 0 <= offset < ADDRESS_RANGE:
            raise ValueError("bad register offset 0x%X" % offset)
        return int(self._mem[offset // 4])

    def write(self, offset, value):
        self._sync()
        value = int(value) & 0xFFFFFFFF
        if offset == CONTROL_OFFSET:
            self._control = value
        elif offset == REQUEST_OFFSET:
            self._request = value
        elif offset == CONFIG_OFFSET:
            self._config = value
        elif offset % 4 or not 0 <= offset < ADDRESS_RANGE:
            raise ValueError("bad register offset 0x%X" % offset)
        # completed_id and the snapshot are read-only: other writes are ignored
        self._mirror_registers()

    # ---- clock -----------------------------------------------------------------------
    @property
    def frame(self):
        """Number of the frame that is arriving now (the first frame is 0)."""
        self._sync()
        return self._t // FRAME_PIXELS

    def goto(self, frame, pixel=0):
        """Manual clock: process the video up to, but not including, this pixel of this frame."""
        if self.clock != "manual":
            raise RuntimeError("goto() needs clock='manual'")
        target = frame * FRAME_PIXELS + pixel
        if target < self._t:
            raise ValueError("cannot go back in time")
        self._target = target
        self._sync()

    def advance(self, frames=1.0):
        """Manual clock: let this many frame periods pass (fractions allowed)."""
        if self.clock != "manual":
            raise RuntimeError("advance() needs clock='manual'")
        self._target = self._t + int(round(frames * FRAME_PIXELS))
        self._sync()

    def wait_frames(self, frames=1.0):
        """Let time pass: sleeps on the wall clock, advances the manual clock."""
        if self.clock == "manual":
            self.advance(frames)
        else:
            time.sleep(frames / self.fps)

    def now(self):
        """Seconds of video time since the first frame started. In manual mode this is the emulated time."""
        if self.clock == "wall":
            return time.monotonic() - self._t0
        return self._target / (self.fps * FRAME_PIXELS)

    def sleep(self, seconds):
        """Sleeps on the wall clock; advances the manual clock."""
        if self.clock == "wall":
            time.sleep(seconds)
        else:
            self._target += int(round(seconds * self.fps * FRAME_PIXELS))
            self._sync()

    def wait_next_frame(self):
        """Return when the next frame starts (what waiting for a frame interrupt does)."""
        self._sync()
        nxt = (self._t // FRAME_PIXELS + 1) * FRAME_PIXELS
        if self.clock == "manual":
            self._target = nxt
        else:
            delay = self._t0 + nxt / (self.fps * FRAME_PIXELS) - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            while self._now() < nxt:
                time.sleep(0.0002)
        self._sync()

    def _now(self):
        return int((time.monotonic() - self._t0) * self.fps * FRAME_PIXELS)

    def _sync(self):
        self._run_to(self._now() if self.clock == "wall" else self._target)
        self._mirror_registers()

    def _mirror_registers(self):
        self._mem[CONTROL_OFFSET // 4] = self._control
        self._mem[REQUEST_OFFSET // 4] = self._request
        self._mem[COMPLETED_OFFSET // 4] = self._published
        self._mem[CONFIG_OFFSET // 4] = self._config

    # ---- the hardware behaviour ------------------------------------------------------
    def _run_to(self, t_end):
        """Process pixels [_t, t_end). The registers do not change during this call."""
        if (t_end - self._t) // FRAME_PIXELS > 8:
            # Long pause with unchanged registers: after four frames nothing changes any more
            # (a waiting request has been served, the history is full or empty), so skip ahead.
            settle = (self._t // FRAME_PIXELS + 5) * FRAME_PIXELS
            self._run_to(settle)
            self._t = (t_end // FRAME_PIXELS) * FRAME_PIXELS
        while self._t < t_end:
            frame, pos = divmod(self._t, FRAME_PIXELS)
            stop = min(t_end - frame * FRAME_PIXELS, FRAME_PIXELS)
            self._run_pixels(frame, pos, stop)
            self._t = frame * FRAME_PIXELS + stop

    def _source_index(self, frame):
        return (frame // self.repeat) % len(self.source)

    def _start_of_frame(self, frame):
        custom = bool(self._control & CONTROL_CUSTOM_CONFIG)
        settings = unpack_settings(self._config) if custom else unpack_settings(pack_settings())
        run_requested = bool(self._control & CONTROL_RUN) and not self._control & CONTROL_RESET
        # the previous frame counts only if it arrived completely while matching was on
        continuing = self._had_frame and self._frame_run and run_requested
        self._history = min(self._history + 1, 2) if continuing else 0
        self._frame_run = run_requested
        self._had_frame = True
        accept = (self._frame_run and self._history == 2
                  and self._request != 0 and self._request != self._published)
        if accept:
            self._active = self._request
            self._new_words = self._words(self._source_index(frame - 2), self._source_index(frame - 1), settings)
            self._new_ids = ((frame - 2) & 0xFFFFFFFF, (frame - 1) & 0xFFFFFFFF)
            self.maps_computed += 1
        if accept or not self._frame_run or self._request == 0:
            self._published = 0
        self._saving = accept

    def _words(self, older, newer, settings):
        """The 880 vector words for two source frames, as the hardware would store them."""
        key = (older, newer) + tuple(settings)
        words = self._cache.get(key)
        if words is None:
            u, v, conf, _, _ = flow_hls(self.source.small(older), self.source.small(newer), *settings)
            words = ((u.astype(np.int32).ravel() & 0xFF)
                     | ((v.astype(np.int32).ravel() & 0xFF) << 8)
                     | (conf.astype(np.int32).ravel() << HLS_CONFIDENT_BIT)).astype(np.uint32)
            if len(self._cache) >= 4096:
                self._cache.clear()
            self._cache[key] = words
        return words

    def warm_up(self, min_contrast=16, min_gap=64, max_mean_sad=24, radius=3):
        """Compute the maps of all frame pairs of the source now, for these settings.

        The model needs some milliseconds per map (17 ms on a laptop); the hardware needs none.
        Without this, the real-time clock runs on while a map is computed and the first pass
        through the source answers later than the hardware would."""
        settings = (min_contrast, min_gap, max_mean_sad, radius)
        n = len(self.source)
        for i in range(n):
            self._words(i, (i + 1) % n, settings)
            if self.repeat > 1:
                self._words(i, i, settings)
        if self.clock == "wall":
            self._t0 = time.monotonic() - self._t / (self.fps * FRAME_PIXELS)   # do not count this time

    def _run_pixels(self, frame, a, b):
        """Pixels a .. b-1 of one frame."""
        if a == 0:
            self._start_of_frame(frame)
            a = 1
            if b <= 1:
                return
        if self._request == 0:
            self._published = 0
            self._saving = False
        elif self._request != self._active:
            self._saving = False          # the request was replaced: stop storing this map
        if not self._saving:
            return
        base = SNAPSHOT_OFFSET // 4
        done_before = min(BLOCK_COUNT, (a - 1) // STEPS_PER_BLOCK)
        done_after = min(BLOCK_COUNT, (b - 1) // STEPS_PER_BLOCK)
        if done_after > done_before:
            self._mem[base + 2 + done_before:base + 2 + done_after] = self._new_words[done_before:done_after]
        if a <= OLDER_ID_PIXEL < b:
            self._mem[base] = self._new_ids[0]
        if a <= NEWER_ID_PIXEL < b:
            self._mem[base + 1] = self._new_ids[1]
        if a <= PUBLISH_PIXEL < b:
            self._published = self._active
            self._saving = False


class _Mode:
    def __init__(self, fps):
        self.width, self.height, self.bits_per_pixel, self.fps = FRAME_WIDTH, FRAME_HEIGHT, 32, int(round(fps))
        self.shape = (FRAME_HEIGHT, FRAME_WIDTH, 4)

    def __repr__(self):
        return "VideoMode: width=%d height=%d bpp=%d fps=%d" % (self.width, self.height, self.bits_per_pixel, self.fps)


class SimHDMIIn:
    """Stands in for overlay.video.hdmi_in: readframe() returns a recent frame as RGBA.

    Follows pynq/lib/video/dma.py with the 4 frame buffers of our design (C_NUM_FSTORES = 4 in
    block_matching.hwh): readframe() returns at once if a frame was completed since the last
    call, otherwise it waits for the next one, and it hands out buffer (active + 2) % 4, i.e.
    the frame that started two frames before the one arriving now. Not yet compared with a board.
    """

    def __init__(self, matcher, frames_behind=2):
        self._matcher = matcher
        self._behind = frames_behind
        self._seen = 0                    # frames completed when readframe() was last called
        self.mode = _Mode(matcher.fps)
        self.tied_to = None

    def configure(self, pixelformat=None):
        return self

    def start(self):
        return self

    def tie(self, channel):
        self.tied_to = channel
        if channel is not None:
            channel.tied = True

    @property
    def activeframe(self):
        """As overlay.video.axi_vdma.readchannel.activeframe: the buffer that is being filled, 0 to 3."""
        return self._matcher.frame % 4

    def readframe(self):
        """Returns a 720x1280x4 array (RGBA). Blocks only if no new frame has arrived yet."""
        if self._matcher.frame <= self._seen:
            self._matcher.wait_next_frame()
        current = self._matcher.frame
        self._seen = current
        index = max(current - self._behind, 0)
        rgb = self._matcher.source.rgb(self._matcher._source_index(index))
        out = np.empty((FRAME_HEIGHT, FRAME_WIDTH, 4), np.uint8)
        out[:, :, :3] = rgb
        out[:, :, 3] = 255
        self.last_index = index           # for tests: which frame was handed out
        return out

    def close(self):
        pass


class SimHDMIOut:
    """Stands in for overlay.video.hdmi_out: keeps the last frame written to the monitor."""

    def __init__(self):
        self.tied = False
        self.frames_written = 0
        self.last_frame = None
        self.mode = None

    def configure(self, mode, pixelformat=None):
        self.mode = mode
        return self

    def start(self):
        return self

    def newframe(self):
        return np.zeros((FRAME_HEIGHT, FRAME_WIDTH, 4), np.uint8)

    def writeframe(self, frame):
        self.tied = False                 # on the board, writing a frame ends the pass-through
        self.last_frame = frame
        self.frames_written += 1

    def close(self):
        pass


class SimFlowOverlay:
    """Emulates overlay.video.flow_overlay_0, the block in ../flow_overlay that draws the arrows.

    control is taken over at a frame start; status shows the bits in use and counts frame
    starts; a map word counts from the moment it is written, also if that map is on screen.
    Here the output frames start together with the input frames; on the board they need not.
    """

    CONTROL, STATUS, MAPS, MAP_WORDS, ADDRESS_RANGE = 0x10, 0x18, 0x2000, 1024, 0x4000

    def __init__(self, matcher):
        self._matcher = matcher
        self.video_on = True              # False: no video reaches the block (hdmi_out not started)
        self.mmio = _SimMMIO(self)
        self._mem = np.zeros(self.ADDRESS_RANGE // 4, np.uint32)
        self._control = self._in_use = self._frames = 0
        self._last = matcher.frame

    def _sync(self):
        frame = self._matcher.frame
        if self.video_on and frame > self._last:
            self._in_use = self._control & 3
            self._frames += frame - self._last
        self._last = frame
        self._mem[self.CONTROL // 4] = self._control
        self._mem[self.STATUS // 4] = (self._frames & 0xFFFFFF) << 8 | self._in_use

    def read(self, offset):
        self._sync()
        if offset % 4 or not 0 <= offset < self.ADDRESS_RANGE:
            raise ValueError("bad register offset 0x%X" % offset)
        return int(self._mem[offset // 4])

    def write(self, offset, value):
        self._sync()
        if offset == self.CONTROL:
            self._control = int(value) & 0xFFFFFFFF
        elif offset % 4 == 0 and self.MAPS <= offset < self.ADDRESS_RANGE:
            self._mem[offset // 4] = int(value) & 0xFFFFFFFF
        self._sync()

    def monitor(self):
        """What the monitor shows now (720 x 1280 x 3): the frame before the one that is arriving,
        as after hdmi_in.tie(hdmi_out), with the arrows of the map in use."""
        self._sync()
        m = self._matcher
        rgb = m.source.rgb(m._source_index(max(m.frame - 1, 0)))
        if not self._in_use & 1:
            return rgb
        start = self.MAPS // 4 + (self.MAP_WORDS if self._in_use & 2 else 0)
        return draw_arrows(rgb, self._mem[start:start + BLOCK_COUNT])


class SimOverlay:
    """Stands in for pynq.Overlay: .video.hdmi_in, .hdmi_out, .block_matching_0, .flow_overlay_0 and
    .axi_vdma (only readchannel.activeframe)."""

    def __init__(self, source=None, fps=60.0, clock="wall", repeat=1):
        source = FrameSource.synthetic() if source is None else source
        matcher = SimMatcher(source, fps=fps, clock=clock, repeat=repeat)
        hdmi_in = SimHDMIIn(matcher)
        self.video = types.SimpleNamespace(hdmi_in=hdmi_in, hdmi_out=SimHDMIOut(), block_matching_0=matcher,
                                           flow_overlay_0=SimFlowOverlay(matcher),
                                           axi_vdma=types.SimpleNamespace(readchannel=hdmi_in))

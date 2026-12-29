"""Driver for the flow_overlay block, which draws the motion arrows into the 60 frames/s video.

The block sits between the frame buffers and the HDMI output. Python only gives it the
vectors to show; the video itself is not touched by software:

    from flow_overlay import FlowOverlay
    arrows = FlowOverlay(overlay.video.flow_overlay_0)
    arrows.test_pattern()                   # every arrow once, to check the picture on the monitor
    arrows.show_motion(dx, dy, shown)       # 22 x 40 arrays, for example a filtered snapshot
    arrows.hide()                           # video unchanged again
    run_live(matcher, display=arrows)       # live_view.py: snapshots -> filters -> monitor

The block holds two maps. show_motion() fills the one that is not on screen and then switches, and
the hardware switches at the start of a video frame, so a half-written map is never visible.
The hardware is in ../flow_overlay; sim_matcher.SimFlowOverlay plays it on a PC.
Python 3.6 or later, needs only NumPy.
"""
import time

import numpy as np

from of_ref import encode_snapshot

ROWS, COLS = 22, 40
CONTROL_OFFSET = 0x10
STATUS_OFFSET = 0x18
MAPS_OFFSET = 0x2000
MAP_WORDS = 1024                            # distance between the two maps
CONTROL_SHOW = 1
CONTROL_MAP = 2


class FlowOverlay:
    """ip: overlay.video.flow_overlay_0 (or a SimFlowOverlay).

    dots     True also marks trusted blocks that do not move, with a blue dot
    timeout  seconds to wait for a frame start before giving up
    """

    def __init__(self, ip, dots=False, timeout=1.0, now=None, sleep=None):
        self.ip = ip
        self.dots = dots
        self.timeout = timeout
        self.now = time.perf_counter if now is None else now
        self.sleep = time.sleep if sleep is None else sleep

    def status(self):
        """(arrows on, map in use, frames seen since the FPGA was loaded; 24 bits)."""
        s = self.ip.read(STATUS_OFFSET)
        return bool(s & CONTROL_SHOW), int(bool(s & CONTROL_MAP)), s >> 8

    def wait_until_used(self):
        """Returns when the hardware uses the last written control word (at most one frame)."""
        t0 = self.now()
        wanted = self.ip.read(CONTROL_OFFSET) & 3
        while self.ip.read(STATUS_OFFSET) & 3 != wanted:
            if self.now() - t0 > self.timeout:
                raise TimeoutError("no video frame passed the flow_overlay block within %.1f s: "
                                   "is hdmi_out started and tied to hdmi_in?" % self.timeout)
            self.sleep(0.0005)

    def show_motion(self, dx, dy, shown):
        """Shows these vectors from the next frame on. Vectors beyond +-3 are not drawn."""
        if not self.dots:
            shown = shown & ((dx != 0) | (dy != 0))
        self.show_words(encode_snapshot(dx, dy, shown)[2:])

    def show_words(self, words):
        """The same for 880 words in the layout of a snapshot (dx, dy, bit 16 = draw)."""
        words = np.ascontiguousarray(words, np.uint32)
        if words.shape != (ROWS * COLS,):
            raise ValueError("expected %d words, got shape %s" % (ROWS * COLS, words.shape))
        self.wait_until_used()              # before that, the other map may still be on screen
        number = 1 - self.status()[1]
        start = MAPS_OFFSET // 4 + number * MAP_WORDS
        self.ip.mmio.array[start:start + ROWS * COLS] = words
        self.ip.write(CONTROL_OFFSET, CONTROL_SHOW | (CONTROL_MAP if number else 0))

    def hide(self):
        """Arrows off from the next frame on."""
        self.ip.write(CONTROL_OFFSET, self.ip.read(CONTROL_OFFSET) & ~CONTROL_SHOW)

    close = hide                            # run_live() calls this at the end

    def test_pattern(self):
        """All 49 vectors in the middle of the screen: dx from -3 to 3 to the right, dy downwards.

        The arrow directions on the monitor must point away from the blue dot in the centre."""
        dx, dy = np.zeros((ROWS, COLS), np.int8), np.zeros((ROWS, COLS), np.int8)
        shown = np.zeros((ROWS, COLS), bool)
        top, left = ROWS // 2 - 3, COLS // 2 - 3
        dy[top:top + 7, left:left + 7], dx[top:top + 7, left:left + 7] = np.mgrid[-3:4, -3:4]
        shown[top:top + 7, left:left + 7] = True
        self.show_words(encode_snapshot(dx, dy, shown)[2:])

    def self_check(self):
        """Writes a map and reads it back, without showing it. Raises if the memory answers wrongly."""
        self.wait_until_used()
        start = MAPS_OFFSET // 4 + (1 - self.status()[1]) * MAP_WORDS
        words = (np.arange(ROWS * COLS, dtype=np.uint32) * 40503 + 977) & 0x1FFFF
        for words in (words, words ^ 0x1FFFF):          # every bit once 0 and once 1
            self.ip.mmio.array[start:start + ROWS * COLS] = words
            back = np.array(self.ip.mmio.array[start:start + ROWS * COLS], copy=True)
            if not (back == words).all():
                raise RuntimeError("%d of %d words read back wrongly: does the bitstream match this driver?"
                                   % ((back != words).sum(), words.size))

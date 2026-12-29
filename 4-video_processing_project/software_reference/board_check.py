"""One run on the board that answers our open questions. Writes one file with the answers.

  on the board   open Board_Check.ipynb and run its cell
  on a PC        python board_check.py       (a rehearsal: the emulator plays the board)

Before the run, connect a 1280 x 720, 60 Hz video source to HDMI IN and a monitor to HDMI OUT, and
play something with movement. The run asks a few yes/no questions about the monitor and writes
board_check_result.html: what worked, all numbers, and one picture of the video with its arrows.
A step that fails is noted and the others go on. HDMI is closed at the end in every case.
"Not decided" means that a step could not be carried out or judged; its text says why.

Python 3.6 or later (PYNQ v2.5). Files: the whole folder 4-video_processing_project.
"""
import base64
import html
import io
import json
import os
import platform
import time
import traceback
from collections import OrderedDict

import numpy as np

import bench
import live_view as lv
from flow_filters import DisplayFilter, moving
from flow_overlay import FlowOverlay
from of_ref import flow_hls

SETTINGS = (16, 64, 24, 3)              # the built-in settings of block_matching
RESULT = "board_check_result.html"

WORDS = {True: "OK", False: "PROBLEM", None: "not decided"}
STEPS = [                               # title, method, steps that must have worked before
    ("Chip file", "load", ()),
    ("Video", "video", ("Chip file",)),
    ("Motion search", "motion_search", ("Video",)),
    ("Chip against Python model", "compare", ("Motion search",)),
    ("Arrow block", "arrow_block", ("Video",)),
    ("Test picture", "test_picture", ("Arrow block",)),
    ("Live arrows", "live_arrows", ("Motion search", "Arrow block")),
    ("Software speed", "software_speed", ()),
]


class NotThere(Exception):
    """This chip file does not have what the step needs. Not a fault."""


class BoardCheck:
    def __init__(self, bitstream=None, seconds=5.0, ask=lambda text: input(text), out=RESULT, overlay=None,
                 now=time.perf_counter, sleep=time.sleep):
        """bitstream  "arrows_trial.bit" (default), "block_matching.bit" (the team's file, without arrows) or a path
        seconds    length of one measurement; the live arrows run three times as long
        ask        function that puts a question to the person at the board; None = ask nothing
        overlay    a sim_matcher.SimOverlay: rehearsal without a board; now, sleep: its clock, for the tests"""
        self.path, self.seconds, self.ask, self.out, self.overlay = bitstream, seconds, ask, out, overlay
        self.now, self.sleep = now, sleep
        self.emulated = overlay is not None
        self.rows = []                  # (title, True / False / None = not decided, text)
        self.numbers = OrderedDict()
        self.answers = []
        self.hdmi_in = self.hdmi_out = self.matcher = self.reader = self.arrows = None
        self.frames = self.picture = None       # five pictures of the live video; one of them with arrows
        self.evidence = None                    # if chip and model differ: what both saw, to find out why

    # ---- the steps: each returns (ok, text) or raises -----------------------------------------
    def load(self):
        self.numbers["versions"] = versions()
        if self.emulated:
            return None, "the emulator plays the board"
        from pynq import Overlay
        if not (self.path and os.path.exists(self.path)):
            self.path = lv.find_bitstream(self.path)
        t0 = time.time()
        self.overlay = Overlay(self.path)
        self.numbers["clocks in MHz"] = clocks()
        return True, "%s loaded in %.1f s" % (os.path.basename(self.path), time.time() - t0)

    def video(self):
        rgba = None
        if not self.emulated:
            from pynq.lib.video import PIXEL_RGBA as rgba
        self.hdmi_in, self.hdmi_out = self.overlay.video.hdmi_in, self.overlay.video.hdmi_out
        print("  waiting for the source on HDMI IN (up to a minute)")
        self.matcher, _, _ = lv.start_video(self.overlay, rgba)
        self.reader = lv.MotionReader(self.matcher, now=self.now, sleep=self.sleep)
        seen = self.question("Does the monitor show the video, clean and moving smoothly?")
        return seen, "input %s" % self.hdmi_in.mode

    def motion_search(self):
        s = lv.run_live(self.matcher, seconds=self.seconds, display="none", retry_static=False, quiet=True,
                        reader=self.reader)
        self.numbers["motion search"] = s
        fps = s["video_fps_from_ids"]
        close = abs(fps - 60) < 0.5 + 2 / self.seconds          # first and last reading: up to a picture off
        return close, ("Python reads %.1f motion maps per second. The chip counts %.2f pictures per second"
                       % (s["updates_per_s"], fps))

    def compare(self):
        """The chip's result on the live video against flow_hls() on the same pictures, three times."""
        different, moved, pairs = [], [], []                     # one number per compared result
        for _ in range(12):
            taken = self.pictures_in_a_row()
            if taken is None:                                    # Python was too slow, a picture was missed
                continue
            frames, (_, _, dx, dy, trusted) = taken
            small = [bench.small_numpy(f) for f in frames]
            wrong = {}
            for pair in (1, 2, 0, 3):                            # 1 is expected, 2 if the request came late
                u, v, conf, _, _ = flow_hls(small[pair], small[pair + 1], *SETTINGS)
                wrong[pair] = int(((u != dx) | (v != dy) | (conf != trusted)).sum())
                if wrong[pair] == 0:
                    break
            pair = min(wrong, key=wrong.get)
            if wrong[pair]:
                data = io.BytesIO()
                np.savez_compressed(data, pictures=np.array([f[::4, ::4] for f in frames]), dx=dx, dy=dy,
                                    trusted=trusted)
                self.evidence = data.getvalue()
            pairs.append(pair)
            different.append(wrong[pair])
            moved.append(int(moving(dx, dy, trusted).sum()))
            self.frames, self.picture = frames, frames[pair][:, :, :3].copy()
            lv.draw_motion(self.picture, dx, dy, DisplayFilter()(dx, dy, trusted))
            if len(pairs) == 3:
                break
        self.numbers["chip against model, per compared result"] = OrderedDict([
            ("blocks different", different), ("blocks moving", moved), ("pair of the five pictures", pairs)])
        if not pairs:
            return None, "Python was too slow to take five pictures in a row"
        return not any(different), ("%d of %d blocks differ on the live video; %d blocks were moving"
                                    % (sum(different), 880 * len(pairs), sum(moved)))

    def pictures_in_a_row(self):
        """Five pictures of the live video, one after the other, and the chip's result for two of them.

        They are taken without copying, so that Python keeps up. The number of the buffer that the
        video DMA fills must go up by one each time; otherwise a picture was missed: returns None."""
        dma = self.overlay.video.axi_vdma.readchannel
        lv.free_frame(self.hdmi_in.readframe())                  # after a pause this can be an old one
        taken, buffers = [self.hdmi_in.readframe()], [dma.activeframe]
        token = self.reader.ask()
        for _ in range(4):
            taken.append(self.hdmi_in.readframe())
            buffers.append(dma.activeframe)
        result = self.reader.read(token)
        complete = all((b - a) % 4 == 1 for a, b in zip(buffers, buffers[1:]))
        frames = [np.array(f) for f in taken] if complete else None
        for f in taken:
            lv.free_frame(f)
        return (frames, result) if complete else None

    def arrow_block(self):
        ip = getattr(self.overlay.video, "flow_overlay_0", None)
        if ip is None:
            raise NotThere("this chip file has no arrow block")
        self.arrows = FlowOverlay(ip, now=self.now, sleep=self.sleep)
        self.arrows.self_check()
        t0, first = self.now(), self.arrows.status()[2]
        self.sleep(1.0)
        fps = ((self.arrows.status()[2] - first) & 0xFFFFFF) / (self.now() - t0)
        self.numbers["pictures per second in the arrow block"] = fps
        return abs(fps - 60) < 2, "its memory works; it counts %.1f pictures per second" % fps

    def test_picture(self):
        self.arrows.test_pattern()
        points = self.question("Do you see 7 x 7 arrows in the middle, all pointing away from the centre?")
        colour = self.question("Are the arrows yellow and is the dot in the centre blue?")
        if self.ask is None:
            self.sleep(self.seconds)
        self.arrows.hide()
        ok = None if None in (points, colour) else points and colour
        return ok, "every arrow once, around a blue dot"

    def live_arrows(self):
        s = lv.run_live(self.matcher, seconds=3 * self.seconds, display=self.arrows, quiet=True, reader=self.reader)
        self.numbers["live arrows"] = s
        ok = self.question("Did yellow arrows appear on the things that moved, pointing the way they moved?")
        return ok, ("%.1f arrow updates per second, %.0f arrows per update"
                    % (s["updates_per_s"], s["arrows_per_update"]))

    def software_speed(self):
        """The same calculation in software, on this processor and on the pictures taken above."""
        frames = self.frames
        if frames is None:
            frames = [np.dstack([f, np.full(f.shape[:2], 255, np.uint8)]) for f in bench.synthetic_frames(5)]
        pairs = len(frames) - 1
        ms = self.numbers["software, ms per picture"] = OrderedDict()
        ms["NumPy"] = 1000 * bench.run_hls_numpy(frames, SETTINGS)[0] / pairs
        try:
            from c_flow import CFlow
            c = CFlow()
        except Exception as e:          # no compiler, or it cannot build here
            return True, "%.0f ms per picture with NumPy. No C version: %s" % (ms["NumPy"], e)
        bench.check_c(frames[:3], SETTINGS, c)
        for name, drawer in (("C", None), ("C and drawing", bench.Drawer(SETTINGS[3]))):
            ms[name] = 1000 * min(bench.run_hls_c(frames, SETTINGS, c, drawer)[0] for _ in range(3)) / pairs
        return True, ("%.0f ms per picture with NumPy, %.1f ms with C, %.1f ms with C and drawing the arrows"
                      % tuple(ms.values()))

    # ---- around the steps ----------------------------------------------------------------------
    def question(self, text):
        """True, False, or None if nobody was asked or the answer is not clear. The answer is kept."""
        if self.ask is None:
            return None
        try:
            answer = self.ask("  " + text + " [y / n, or describe what you see] ").strip()
        except Exception as e:                                  # no keyboard: go on with what needs no answer
            answer = "(could not ask: %s)" % type(e).__name__
        self.answers.append((text, answer))
        return {"y": True, "n": False, "yes": True, "no": False}.get(answer.lower())

    def note(self, title, ok, text):
        self.rows.append((title, ok, text))
        print("  %s: %s" % (WORDS[ok], text))

    def run(self):
        usable = set()
        try:
            for title, method, needs in STEPS:
                print(title)
                missing = [n for n in needs if n not in usable]
                if missing:
                    self.note(title, None, "skipped, it needs: " + ", ".join(missing))
                    continue
                try:
                    ok, text = getattr(self, method)()
                    usable.add(title)
                except NotThere as e:
                    ok, text = None, str(e)
                except (Exception, SystemExit) as e:
                    ok, text = False, "%s: %s" % (type(e).__name__, e)
                    self.numbers["error in " + title] = traceback.format_exc()
                self.note(title, ok, text)
        except KeyboardInterrupt:
            self.note("Stopped", False, "stopped by hand before the end")
        finally:
            self.close()
            self.write()
        return self

    def close(self):
        """Arrows off, matching off, HDMI closed. Otherwise the board often needs a restart."""
        for action in (self.arrows and self.arrows.hide, self.matcher and (lambda: lv.stop_matching(self.matcher)),
                       self.hdmi_out and self.hdmi_out.close, self.hdmi_in and self.hdmi_in.close):
            try:
                if action:
                    action()
            except Exception as e:
                self.numbers["error while closing"] = repr(e)

    def titles(self, state):
        """The steps with this state (True, False or None), or "none"."""
        return ", ".join(title for title, ok, _ in self.rows if ok is state) or "none"

    def write(self):
        esc = html.escape
        colour = {True: "#d9f2d9", False: "#ffd6d6", None: "#eeeeee"}
        title = "Rehearsal on a PC, NOT a board" if self.emulated else "Board check"
        rows = "".join("<tr style='background:%s'><td>%s</td><td>%s</td><td>%s</td></tr>"
                       % (colour[ok], esc(name), WORDS[ok], esc(text)) for name, ok, text in self.rows)
        rows += "".join("<tr><td>Answer</td><td>%s</td><td>%s</td></tr>" % (esc(a), esc(q)) for q, a in self.answers)
        picture = ""
        if self.picture is not None:
            data = base64.b64encode(lv.encode_jpeg(self.picture, 85)).decode()
            picture = ("<p>A picture of the live video with the arrows of the chip's result, drawn by Python:</p>"
                       "<img style='max-width:100%%' src='data:image/jpeg;base64,%s'>" % data)
        if self.evidence is not None:
            data = base64.b64encode(self.evidence).decode()
            picture += ("<p><a download='different_result.npz' href='data:application/octet-stream;base64,%s'>"
                        "Data of a result that differs from the model</a></p>" % data)
        numbers = esc(json.dumps(self.numbers, indent=1, default=float))
        page = ("<!DOCTYPE html><html lang='en'><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width'>"
                "<title>%s</title><style>body{font:16px sans-serif;max-width:900px;margin:24px auto;padding:0 12px}"
                "table{border-collapse:collapse}td{border:1px solid #999;padding:6px 10px}pre{overflow:auto}</style>"
                "<h1>%s</h1><p>Chip file: %s. Clock of this computer: %s.<br><b>Problems: %s. Not decided: %s.</b></p>"
                "<table>%s</table>%s"
                "<h2>All numbers</h2><pre>%s</pre></html>"
                % (title, title, esc(os.path.basename(self.path or "none")), time.strftime("%Y-%m-%d %H:%M"),
                   self.titles(False), self.titles(None), rows, picture, numbers))
        with open(self.out, "w", encoding="utf-8") as f:
            f.write(page)
        print("\nProblems: %s\nNot decided: %s\n\nPlease send back the file %s. It holds one picture of the video "
              "that was playing." % (self.titles(False), self.titles(None), self.out))


def versions():
    v = OrderedDict([("board", os.environ.get("BOARD")), ("machine", platform.machine()),
                     ("python", platform.python_version()), ("numpy", np.__version__),
                     ("opencv", getattr(lv.cv2, "__version__", None))])
    try:
        import pynq
        v["pynq"] = pynq.__version__
    except ImportError:
        pass
    return v


def clocks():
    """Processor and video clock as they are set now; the design needs 142.86 MHz for the video."""
    try:
        from pynq import Clocks
        return OrderedDict([("processor", Clocks.cpu_mhz), ("video", Clocks.fclk1_mhz)])
    except Exception as e:
        return repr(e)


def run(**options):
    """See BoardCheck.__init__ for the options. Without PYNQ the emulator plays the board."""
    if "overlay" not in options:
        try:
            import pynq                                     # noqa: F401
        except ImportError:
            from sim_matcher import FrameSource, SimOverlay
            print("No PYNQ here: a rehearsal with the emulator. The result says nothing about a board.\n")
            options["overlay"] = SimOverlay(FrameSource.synthetic(keep="raw"))      # exact pictures, no JPEG
            options["overlay"].video.block_matching_0.warm_up()
    return BoardCheck(**options).run()


if __name__ == "__main__":
    run()

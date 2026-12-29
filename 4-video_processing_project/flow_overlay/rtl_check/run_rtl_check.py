"""Simulates the Verilog generated from flow_overlay.cpp and compares its video with the Python model.

  vitis_hls -f ../run_hls.tcl                       first: generates the Verilog
  python run_rtl_check.py [--vivado D:/Xilinx/Vivado/2023.1]      about a minute, needs xsim

full    one complete 720p frame, one pixel per clock: all 49 vectors and real motion vectors
stalls  short frames with random gaps and back-pressure; while one map is on screen the other
        one is filled, and control is switched in the middle of a frame
"""
import argparse
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SOFTWARE = os.path.join(HERE, "..", "..", "software_reference")
sys.path.insert(0, SOFTWARE)
from flow_filters import DisplayFilter, moving                              # noqa: E402
from of_ref import analyse, encode_snapshot, prepare                        # noqa: E402
from overlay_model import COLS, ROWS, draw                                  # noqa: E402
from sim_matcher import FrameSource                                         # noqa: E402

CONTROL, STATUS, ARROWS, MAP_BYTES = 0x10, 0x18, 0x2000, 4096
SHOW, MAP1 = 1, 2


def all_vectors(rng):
    """880 words: every vector once, vectors that must not be drawn, then random ones."""
    v = [(x, y, 1) for y in range(-3, 4) for x in range(-3, 4)]
    v += [(x, y, 0) for y in range(-3, 4) for x in range(-3, 4)] + [(4, 0, 1), (0, -4, 1), (-128, 127, 1)]
    v += [tuple(rng.integers(-3, 4, 2)) + (rng.integers(0, 2),) for _ in range(ROWS * COLS - len(v))]
    v = np.array(v, np.int32).reshape(ROWS, COLS, 3)
    junk = rng.integers(0, 1 << 15, ROWS * COLS).astype(np.uint32) << 17       # bits 17-31 have no meaning
    return encode_snapshot(v[..., 0], v[..., 1], v[..., 2])[2:] | junk


def to_words(frame, rng):
    f = frame.astype(np.uint32)
    top = rng.integers(0, 256, f.shape[:2]).astype(np.uint32) << 24            # must pass unchanged
    return f[..., 0] | (f[..., 1] << 8) | (f[..., 2] << 16) | top


def map_writes(pixel, number, words):
    return ["%d %x %x" % (pixel, ARROWS + number * MAP_BYTES + 4 * i, w) for i, w in enumerate(words)]


def make_case(folder, frames, writes, shown, rng):
    """frames: pictures; shown: per frame None (video unchanged) or the 880 words on screen."""
    os.makedirs(folder)
    video, expected, total = [], [], 0
    for f, words in zip(frames, shown):
        w = to_words(f, rng)
        full = np.zeros((720, 1280, 3), np.uint8)
        full[:len(f)] = f
        e = draw(full, words)[:len(f)] if words is not None else f
        e = e.astype(np.uint32)
        video.append(w.astype(">u4").tobytes())
        expected.append(((w & 0xFF000000) | e[..., 0] | (e[..., 1] << 8) | (e[..., 2] << 16)).astype(">u4").tobytes())
        total += w.size
    for name, text in (("lines.txt", "\n".join(str(len(f)) for f in frames)), ("writes.txt", "\n".join(writes))):
        with open(os.path.join(folder, name), "w") as out:
            out.write(text + "\n")
    for name, blob in (("video.bin", video), ("expected.bin", expected)):
        with open(os.path.join(folder, name), "wb") as out:
            out.write(b"".join(blob))
    return total


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vivado", default=os.environ.get("XILINX_VIVADO"), help="Vivado folder (default: XILINX_VIVADO)")
    ap.add_argument("--verilog", default=os.path.join(HERE, "..", "build", "hls", "solution1", "syn", "verilog"))
    a = ap.parse_args()
    if not a.vivado:
        ap.error("give --vivado or set XILINX_VIVADO")
    ext = ".bat" if os.name == "nt" else ""
    work = os.path.abspath(os.path.join(HERE, "..", "build", "rtl_check"))
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)

    def tool(folder, name, *args):
        # xsim's batch files split arguments at "=", so the arguments are quoted in a small script
        line = '"%s" %s' % (os.path.join(a.vivado, "bin", name + ext), " ".join('"%s"' % x for x in args))
        script = os.path.join(folder, "run_%s%s" % (name, ".bat" if os.name == "nt" else ".sh"))
        with open(script, "w") as f:
            f.write(("@echo off\ncall " if os.name == "nt" else "") + line + "\n")
        r = subprocess.run([script] if os.name == "nt" else ["sh", script], cwd=folder, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, universal_newlines=True, errors="replace")
        return r.returncode, r.stdout

    for f in os.listdir(a.verilog):
        shutil.copy(os.path.join(a.verilog, f), work)
    verilog = sorted(f for f in os.listdir(work) if f.endswith(".v"))
    for name, args in (("xvlog", verilog), ("xvlog", ["-sv", os.path.join(HERE, "tb_rtl.sv")]),
                       ("xelab", ["tb_rtl", "-s", "check", "-debug", "off", "-timescale", "1ns/1ps"])):
        code, text = tool(work, name, *args)
        if code or "ERROR" in text:
            sys.exit(text[-2000:])

    rng = np.random.default_rng(1)
    scene = FrameSource.synthetic()
    pic = [scene.rgb(i) for i in range(4)]
    dx, dy, trusted = analyse(prepare(pic[0], "hls"), prepare(pic[1], "hls"), "hls")
    motion = encode_snapshot(dx, dy, moving(dx, dy, DisplayFilter()(dx, dy, trusted)))[2:]
    test = all_vectors(rng)
    line = 1280
    mixed = np.where(np.arange(ROWS * COLS) < 440, test, motion)
    cases = {"full": (0, [pic[0][:4], pic[1]], map_writes(0, 0, mixed) + ["%d %x %x" % (line, CONTROL, SHOW)],
                      [None, mixed], SHOW)}
    # stalls: frames of 48 lines; everything written in the middle of a frame counts from the next one
    n = 48 * line
    frames = [pic[i % 4][k:k + 48] for i, k in enumerate((0, 100, 200, 300, 400))]
    writes = (map_writes(0, 0, test) + ["%d %x %x" % (n // 2, CONTROL, SHOW)]                    # frame 0: off
              + map_writes(n + 2000, 1, test[::-1]) + ["%d %x %x" % (n + n // 2, CONTROL, SHOW | MAP1)]     # 1: map 0
              + map_writes(2 * n + 2000, 0, motion | (1 << 16)) + ["%d %x %x" % (2 * n + n // 2, CONTROL, SHOW)]  # 2: map 1
              + ["%d %x %x" % (3 * n + n // 2, CONTROL, MAP1)])                                  # 3: map 0; 4: off
    cases["stalls"] = (1, frames, writes, [None, test, test[::-1], motion | (1 << 16), None], MAP1)

    def run(item):
        name, (stalls, fr, wr, shown, last_control) = item
        folder = os.path.join(work, name)
        total = make_case(folder, fr, wr, shown, np.random.default_rng(2))
        shutil.copytree(os.path.join(work, "xsim.dir"), os.path.join(folder, "xsim.dir"))
        for f in os.listdir(work):
            if f.endswith(".dat"):
                shutil.copy(os.path.join(work, f), folder)
        _, text = tool(folder, "xsim", "check", "-R", "-testplusarg", "stalls=%d" % stalls,
                       "-testplusarg", "total=%d" % total)
        result = [l for l in text.splitlines() if l.startswith("RESULT")]
        want = "pixels %d wrong 0 " % total
        status = "status %08x" % (len(fr) << 8 | last_control)
        good = bool(result) and want in result[0] and status in result[0]
        return name, good, result[0] if result else text[-1500:]

    with ThreadPoolExecutor(len(cases)) as ex:
        results = list(ex.map(run, cases.items()))
    for name, good, text in results:
        print("%-7s %s  %s" % (name, "PASS" if good else "FAIL", text))
    sys.exit(0 if all(r[1] for r in results) else 1)


if __name__ == "__main__":
    main()

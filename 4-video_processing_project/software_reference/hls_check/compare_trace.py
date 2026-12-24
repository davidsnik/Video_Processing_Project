"""Check sim_matcher.py (the register-level emulator) against the HLS C simulation.

  python compare_trace.py FRAMES_LIST SCRIPT HLS_TRACE

FRAMES_LIST  the list of PNG paths given to trace_tb.cpp
SCRIPT       the register script given to trace_tb.cpp (format: see trace_tb.cpp)
HLS_TRACE    the file trace_tb.cpp wrote
Runs the same script on SimMatcher with the manual clock and compares, at every checkpoint,
completed_id and all 882 snapshot words.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from sim_matcher import (CONFIG_OFFSET, CONTROL_OFFSET, COMPLETED_OFFSET, FRAME_PIXELS,   # noqa: E402
                         REQUEST_OFFSET, SNAPSHOT_OFFSET, SNAPSHOT_WORDS, FrameSource, SimMatcher)


def read_script(path):
    frames = []
    for line in open(path):
        parts = line.split("#")[0].split()
        if not parts:
            continue
        if parts[0] == "F":
            frames.append({"control": int(parts[1], 16), "request": int(parts[2]), "config": int(parts[3], 16),
                           "events": []})
        elif parts[0] == "R":
            frames[-1]["events"].append((int(parts[1]), 0, int(parts[2])))     # before the pixel
        elif parts[0] == "C":
            frames[-1]["events"].append((int(parts[1]), 1, None))              # after the pixel
        else:
            raise ValueError("bad script line: " + line)
    return frames


def main():
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    paths = [p.strip() for p in open(sys.argv[1]) if p.strip()]
    script = read_script(sys.argv[2])
    hls = [l.split() for l in open(sys.argv[3]) if l.strip()]
    sim = SimMatcher(FrameSource.from_files(paths), clock="manual")
    base = SNAPSHOT_OFFSET // 4
    rows = []
    for f, fs in enumerate(script):
        sim.goto(f, 0)
        sim.write(CONTROL_OFFSET, fs["control"])
        sim.write(CONFIG_OFFSET, fs["config"])
        sim.write(REQUEST_OFFSET, fs["request"])
        events = sorted(set(fs["events"] + [(FRAME_PIXELS - 1, 1, None)]))
        for pixel, kind, value in events:
            if kind == 0:
                sim.goto(f, pixel)
                sim.write(REQUEST_OFFSET, value)
            else:
                sim.goto(f, pixel + 1)
                rows.append((f, pixel, sim.read(COMPLETED_OFFSET), sim.mmio.array[base:base + SNAPSHOT_WORDS].copy()))
    if len(rows) != len(hls):
        raise SystemExit("MISMATCH: %d checkpoints here, %d in the HLS trace" % (len(rows), len(hls)))
    bad_id = bad_words = 0
    print("frame   pixel  completed (HLS / emulator)  snapshot words that differ")
    for (f, pixel, completed, words), parts in zip(rows, hls):
        if (int(parts[0]), int(parts[1])) != (f, pixel):
            raise SystemExit("MISMATCH: checkpoint order differs at frame %d pixel %d" % (f, pixel))
        h_completed = int(parts[2])
        h_words = np.array([int(x, 16) for x in parts[3:]], np.uint32)
        diff = int((h_words != words).sum())
        bad_id += h_completed != completed
        bad_words += diff > 0
        print("%5d %7d  %9d / %-9d  %5d%s" % (f, pixel, h_completed, completed, diff,
                                               "" if h_completed == completed and diff == 0 else "   <-- differs"))
    print("\n%d frames, %d checkpoints: %d with a different completed_id, %d with different snapshot words"
          % (len(script), len(rows), bad_id, bad_words))
    print("RESULT:", "MATCH" if bad_id == 0 and bad_words == 0 else "MISMATCH")


if __name__ == "__main__":
    main()

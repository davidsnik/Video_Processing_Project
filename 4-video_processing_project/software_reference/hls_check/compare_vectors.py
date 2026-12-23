"""Compare snapshots dumped from the HLS C simulation with of_ref.py (rules="hls").

  python compare_vectors.py FRAMES_LIST HLS_VECTORS [--config HEX] [--ref-rules]

FRAMES_LIST  the list of PNG paths given to dump_tb.cpp (one per line)
HLS_VECTORS  the file dump_tb.cpp wrote: per pair "older_id newer_id w0 ... w879" (words in hex)
Pair k (k = 0, 1, ...) is frames k -> k+1 of the list.
--config     the config_word (hex) given to dump_tb.cpp; without it the hardware defaults are used.
--ref-rules  also report how far the original software rules are from the hardware.
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gen_test import imread_rgb                                     # noqa: E402
from of_ref import (box_down, block_flow, confident, decode_snapshot, flow_hls,   # noqa: E402
                    pack_settings, subsample, texture, to_gray, unpack_settings)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("frames_list")
    ap.add_argument("hls_vectors")
    ap.add_argument("--config", help="config_word in hex")
    ap.add_argument("--ref-rules", action="store_true")
    a = ap.parse_args()
    word = int(a.config, 16) if a.config else pack_settings()
    con_t, gap_t, mean_t, radius = unpack_settings(word)
    print("settings: %s config_word 0x%08X = min contrast %d, min SAD gap %d, max mean SAD %d, radius %d"
          % ("custom" if a.config else "default", word, con_t, gap_t, mean_t, radius))
    paths = [p.strip() for p in open(a.frames_list) if p.strip()]
    lines = [l.split() for l in open(a.hls_vectors) if l.strip()]
    rgb = [imread_rgb(p) for p in paths]
    tot = {"pairs": 0, "vec": 0, "conf": 0, "ids": 0, "ref_vec": 0, "ref_shown": 0}
    print("pair  frames                        vector diff  confidence diff  confident")
    for k, parts in enumerate(lines):
        words = [int(parts[0]), int(parts[1])] + [int(x, 16) for x in parts[2:]]
        older, newer, hu, hv, hc = decode_snapshot(words)
        su, sv, sc, _, _ = flow_hls(subsample(to_gray(rgb[k])), subsample(to_gray(rgb[k + 1])),
                                    con_t, gap_t, mean_t, radius)
        dv = int(((hu != su) | (hv != sv)).sum())
        dc = int((hc != sc).sum())
        ids_ok = (older, newer) == (k, k + 1)
        tot["pairs"] += 1
        tot["vec"] += dv
        tot["conf"] += dc
        tot["ids"] += 0 if ids_ok else 1
        name = "%s -> %s" % (os.path.basename(os.path.dirname(paths[k])) + "/" + os.path.basename(paths[k]),
                             os.path.basename(paths[k + 1]))
        print("%4d  %-30s %11d  %15d  %8.1f%%%s" % (k, name[:30], dv, dc, 100 * hc.mean(),
                                                  "" if ids_ok else "  (frame IDs %d,%d)" % (older, newer)))
        if a.ref_rules:
            p, c = box_down(to_gray(rgb[k])), box_down(to_gray(rgb[k + 1]))
            u, v, best, second = block_flow(p, c)
            shown = confident(u, v, best, second, texture(p))
            tot["ref_vec"] += int(((u != hu) | (v != hv)).sum())
            tot["ref_shown"] += int((shown != (hc & ((hu != 0) | (hv != 0)))).sum())
    n = tot["pairs"] * 880
    print("\n%d pairs, %d blocks" % (tot["pairs"], n))
    print("rules='hls' vs HLS: %d blocks with a different vector, %d with a different confidence bit, "
          "%d pairs with wrong frame IDs" % (tot["vec"], tot["conf"], tot["ids"]))
    if a.ref_rules:
        print("rules='ref' vs HLS: %d blocks with a different vector (%.1f%%), %d blocks shown differently (%.1f%%)"
              % (tot["ref_vec"], 100.0 * tot["ref_vec"] / n, tot["ref_shown"], 100.0 * tot["ref_shown"] / n))
    print("RESULT:", "MATCH" if tot["vec"] == 0 and tot["conf"] == 0 and tot["ids"] == 0 else "MISMATCH")


if __name__ == "__main__":
    main()

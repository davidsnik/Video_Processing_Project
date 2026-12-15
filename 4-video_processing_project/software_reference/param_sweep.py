"""Design-space comparison (software side): downsample factor x search radius.

  python param_sweep.py                      built-in smooth-noise picture
  python param_sweep.py --image photo.jpg    your own detailed photo (better for the report)
  options: --csv sweep.csv

For each of the 6 settings (ds = 4 or 8, r = 2, 3 or 4) it shifts the whole picture by known
amounts and reports, in ORIGINAL pixels so the settings can be compared with each other:
  range      largest motion that can be measured = r * ds pixels per frame
  epe        mean endpoint error over the listed motions (all blocks, border ring left out)
  wrong      share of SHOWN blocks whose vector is not the nearest possible one
  ms         time for one flow update on this machine, without the colour overlay
Block size stays 8x8 analysis pixels and the thresholds stay at their defaults.
"""
import argparse
import time

import cv2
import numpy as np

from gen_test import H, PAD, W, crop, imread_rgb, smooth_noise
from of_ref import flow_between

SPEEDS = [4, 8, 12, 16, 24, 32]                  # horizontal motion, original px per frame
EXTRA = [(0, 8), (8, -8), (-16, 8)]              # a vertical and two diagonal motions
CONFIGS = [(ds, r) for ds in (4, 8) for r in (2, 3, 4)]
STORAGE_KIB = {4: 168.8, 8: 42.2}                # from the proposal's feasibility table


def measure(f0, f1, dx, dy, ds, r):
    """Errors in original pixels for one known global motion."""
    u, v, shown = flow_between(f0, f1, ds=ds, r=r)
    inner = (slice(1, -1), slice(1, -1))
    eu = u[inner].astype(np.float64) * ds - dx
    ev = v[inner].astype(np.float64) * ds - dy
    err = np.hypot(eu, ev)
    nearest = (np.abs(eu) <= ds / 2.0) & (np.abs(ev) <= ds / 2.0)
    s = shown[inner]
    return {"epe": float(err.mean()), "shown": float(s.mean()),
            "wrong_shown": float((~nearest & s).sum() / max(1, s.sum()))}


def time_update(f0, f1, ds, r, n=10, repeats=3):
    flow_between(f0, f1, ds=ds, r=r)
    best = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        for _ in range(n):
            flow_between(f0, f1, ds=ds, r=r)
        best.append((time.perf_counter() - t0) / n)
    return 1000 * sorted(best)[len(best) // 2]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--image")
    ap.add_argument("--csv")
    a = ap.parse_args()
    if a.image:
        big = cv2.resize(imread_rgb(a.image), (W + 2 * PAD, H + 2 * PAD), interpolation=cv2.INTER_AREA)
    else:
        big = smooth_noise()
    f0 = crop(big, 0, 0)
    motions = [(s, 0) for s in SPEEDS] + EXTRA
    frames = {m: crop(big, m[0], m[1]) for m in motions}

    rows = []
    for ds, r in CONFIGS:
        res = {m: measure(f0, frames[m], m[0], m[1], ds, r) for m in motions}
        in_range = [m for m in motions if max(abs(m[0]), abs(m[1])) <= r * ds]
        rows.append({
            "ds": ds, "r": r, "cand": (2 * r + 1) ** 2, "range": r * ds,
            "blocks": (W // ds // 8) * (H // ds // 8), "kib": STORAGE_KIB[ds],
            "epe_in": float(np.mean([res[m]["epe"] for m in in_range])),
            "shown_in": float(np.mean([res[m]["shown"] for m in in_range])),
            "wrong_in": float(np.mean([res[m]["wrong_shown"] for m in in_range])),
            "n_in": len(in_range), "ms": time_update(f0, frames[(8, 0)], ds, r),
            "per_speed": [res[(s, 0)] for s in SPEEDS]})

    print("picture: %s" % (a.image or "built-in smooth noise"))
    print("\nSummary (motions within each setting's own range)")
    print("%3s %2s %5s %6s %7s %8s %7s %7s %7s %8s %8s"
          % ("ds", "r", "cand", "range", "blocks", "KiB", "tested", "epe_px", "shown", "wrong", "ms"))
    for x in rows:
        print("%3d %2d %5d %6d %7d %8.1f %7d %7.2f %6.1f%% %6.1f%% %8.1f"
              % (x["ds"], x["r"], x["cand"], x["range"], x["blocks"], x["kib"], x["n_in"],
                 x["epe_in"], 100 * x["shown_in"], 100 * x["wrong_in"], x["ms"]))

    print("\nEndpoint error in original px, per horizontal speed (px/frame); * = outside the range")
    print("%3s %2s " % ("ds", "r") + " ".join("%8d" % s for s in SPEEDS))
    for x in rows:
        cells = ["%7.2f%s" % (p["epe"], "*" if s > x["range"] else " ") for s, p in zip(SPEEDS, x["per_speed"])]
        print("%3d %2d " % (x["ds"], x["r"]) + " ".join(cells))

    print("\nShare of blocks shown, per horizontal speed (outside the range these are false vectors)")
    print("%3s %2s " % ("ds", "r") + " ".join("%8d" % s for s in SPEEDS))
    for x in rows:
        cells = ["%6.1f%%%s" % (100 * p["shown"], "*" if s > x["range"] else " ")
                 for s, p in zip(SPEEDS, x["per_speed"])]
        print("%3d %2d " % (x["ds"], x["r"]) + " ".join(cells))

    if a.csv:
        with open(a.csv, "w") as f:
            f.write("ds,r,candidates,range_px,blocks,storage_kib,motions_in_range,epe_px,shown,wrong_shown,ms_per_update,"
                    + ",".join("epe_%dpx" % s for s in SPEEDS) + "," + ",".join("shown_%dpx" % s for s in SPEEDS) + "\n")
            for x in rows:
                f.write("%d,%d,%d,%d,%d,%.1f,%d,%.4f,%.4f,%.4f,%.2f,%s,%s\n"
                        % (x["ds"], x["r"], x["cand"], x["range"], x["blocks"], x["kib"], x["n_in"], x["epe_in"],
                           x["shown_in"], x["wrong_in"], x["ms"],
                           ",".join("%.4f" % p["epe"] for p in x["per_speed"]),
                           ",".join("%.4f" % p["shown"] for p in x["per_speed"])))
        print("\nsaved:", a.csv)


if __name__ == "__main__":
    main()

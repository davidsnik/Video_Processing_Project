"""C version of the hardware rules (c_ref/block_match.c), loaded with ctypes.

  from c_flow import CFlow
  c = CFlow()                       # builds the library on first use; needs a C compiler
  small = c.small(frame)            # 720x1280x3 or x4 uint8 -> 180x320 grey
  words = c.flow(prev_small, cur_small)          # 880 words as in the snapshot RAM
  words, best, second = c.flow(prev_small, cur_small, details=True)

Compiler: the environment variable CC, else gcc, cc or clang on the PATH.
Flags: the environment variable CFLAGS, else -O3 plus the options for this processor.
Run this file to build the library and compare it with of_ref.flow_hls on random images.
"""
import ctypes
import os
import platform
import shutil
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, "c_ref", "block_match.c")


def library_path():
    ext = {"Windows": "dll", "Darwin": "dylib"}.get(platform.system(), "so")
    return os.path.join(HERE, "c_ref", "libblock_match_%s.%s" % (platform.machine().lower(), ext))


def find_compiler():
    cc = os.environ.get("CC")
    if cc:
        return cc
    for name in ("gcc", "cc", "clang"):
        if shutil.which(name):
            return name
    return None


def default_flags():
    machine = platform.machine().lower()
    if machine.startswith("arm"):                          # PYNQ-Z2: 32-bit Cortex-A9 with NEON
        return ["-O3", "-mcpu=cortex-a9", "-mfpu=neon", "-mfloat-abi=hard"]
    if machine in ("x86_64", "amd64"):
        return ["-O3", "-march=native"]
    return ["-O3"]


def build(force=False):
    """Compile the library if it is missing or older than the source. Returns (path, command)."""
    out = library_path()
    if not force and os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(SOURCE):
        return out, None
    cc = find_compiler()
    if cc is None:
        raise RuntimeError("no C compiler found: set the environment variable CC, or install gcc")
    flags = os.environ["CFLAGS"].split() if os.environ.get("CFLAGS") else default_flags()
    cmd = [cc] + flags + ["-shared", "-o", out, SOURCE]
    if platform.system() == "Windows":
        cmd.insert(1, "-static-libgcc")
        env = dict(os.environ)                             # the compiler needs its own DLLs
        if os.path.dirname(cc):
            env["PATH"] = os.path.dirname(cc) + os.pathsep + env.get("PATH", "")
    else:
        cmd.insert(1, "-fPIC")
        env = None
    subprocess.check_call(cmd, env=env)
    return out, " ".join(cmd)


class CFlow:
    def __init__(self, force_build=False):
        self.path, self.build_command = build(force_build)
        lib = ctypes.CDLL(self.path)
        u8 = ctypes.POINTER(ctypes.c_uint8)
        lib.bm_small.argtypes = [u8, ctypes.c_int, u8]
        lib.bm_small.restype = None
        lib.bm_flow.argtypes = [u8, u8, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint16),
                                ctypes.POINTER(ctypes.c_uint16)]
        lib.bm_flow.restype = None
        self._lib = lib
        self._u8 = u8

    def small(self, frame):
        """frame: 720 x 1280 x 3 (RGB) or x 4 (RGBA) uint8, C-contiguous. Returns 180 x 320 uint8."""
        if (frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[:2] != (720, 1280)
                or frame.shape[2] not in (3, 4) or not frame.flags["C_CONTIGUOUS"]):
            raise ValueError("frame must be a C-contiguous 720x1280x3 or x4 uint8 array")
        out = np.empty((180, 320), np.uint8)
        self._lib.bm_small(frame.ctypes.data_as(self._u8), frame.shape[2], out.ctypes.data_as(self._u8))
        return out

    def flow(self, prev_small, cur_small, min_contrast=16, min_gap=64, max_mean_sad=24, radius=3, details=False):
        """Returns the 880 result words; with details=True also best and second (22 x 40)."""
        for a in (prev_small, cur_small):
            if a.dtype != np.uint8 or a.shape != (180, 320) or not a.flags["C_CONTIGUOUS"]:
                raise ValueError("images must be C-contiguous 180x320 uint8 arrays")
        if not (0 <= min_contrast <= 255 and 0 <= min_gap <= 16383 and 0 <= max_mean_sad <= 255
                and 0 <= radius <= 3):
            raise ValueError("setting out of range")
        words = np.empty(880, np.uint32)
        best = second = None
        pb = ps = None
        if details:
            best, second = np.empty((22, 40), np.uint16), np.empty((22, 40), np.uint16)
            pb = best.ctypes.data_as(ctypes.POINTER(ctypes.c_uint16))
            ps = second.ctypes.data_as(ctypes.POINTER(ctypes.c_uint16))
        self._lib.bm_flow(prev_small.ctypes.data_as(self._u8), cur_small.ctypes.data_as(self._u8),
                          int(min_contrast), int(min_gap), int(max_mean_sad), int(radius),
                          words.ctypes.data_as(ctypes.POINTER(ctypes.c_uint32)), pb, ps)
        return (words, best, second) if details else words


def self_check(c, pairs=40, seed=0):
    """Compare with of_ref on random and structured images, all radii. Returns blocks compared."""
    from of_ref import encode_snapshot, flow_hls, subsample, to_gray
    rng = np.random.RandomState(seed)
    settings = [(16, 64, 24, 3), (8, 32, 30, 2), (16, 64, 24, 1), (16, 0, 24, 0), (16, 64, 24, 0), (0, 0, 255, 3)]
    blocks = 0
    for i in range(pairs):
        kind = i % 4
        if kind == 0:                                      # noise
            a = rng.randint(0, 256, (180, 320)).astype(np.uint8)
            b = rng.randint(0, 256, (180, 320)).astype(np.uint8)
        elif kind == 1:                                    # shifted texture: exact matches and ties
            t = np.repeat(np.repeat(rng.randint(0, 256, (50, 85)).astype(np.uint8), 4, axis=0), 4, axis=1)
            dx, dy = rng.randint(-4, 5), rng.randint(-4, 5)
            a = np.ascontiguousarray(t[8:188, 8:328])
            b = np.ascontiguousarray(t[8 + dy:188 + dy, 8 + dx:328 + dx])
        elif kind == 2:                                    # flat areas: many equal sums
            a = np.full((180, 320), rng.randint(0, 256), np.uint8)
            b = a.copy()
            a[40:90, 100:200] = rng.randint(0, 256, (50, 100))
            b[42:92, 101:201] = a[40:90, 100:200]
        else:                                              # from a full RGB / RGBA frame
            channels = 3 + (i // 4) % 2
            f0 = rng.randint(0, 256, (720, 1280, channels)).astype(np.uint8)
            f1 = np.roll(f0, (4 * rng.randint(-3, 4), 4 * rng.randint(-3, 4)), axis=(0, 1))
            a, b = c.small(f0), c.small(f1)
            if not (a == subsample(to_gray(f0))).all() or not (b == subsample(to_gray(f1))).all():
                raise AssertionError("bm_small differs from subsample(to_gray())")
        for s in settings:
            words, best, second = c.flow(a, b, *s, details=True)
            u, v, conf, rbest, rsecond = flow_hls(a, b, *s)
            if not (words == encode_snapshot(u, v, conf)[2:]).all():
                raise AssertionError("C result differs from flow_hls: pair %d, settings %s" % (i, s))
            if not ((best == rbest).all() and (second == rsecond).all()):
                raise AssertionError("C sums differ from flow_hls: pair %d, settings %s" % (i, s))
            blocks += 880
    return blocks


if __name__ == "__main__":
    c = CFlow(force_build="--rebuild" in sys.argv)
    if c.build_command:
        print("built:", c.build_command)
    print("library:", c.path)
    print("same result as of_ref.flow_hls on %d blocks (40 image pairs x 6 settings)" % self_check(c))

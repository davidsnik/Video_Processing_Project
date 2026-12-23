"""Optical-flow software reference (golden model) for the CESE4090 project.

Two rule sets:
  rules="ref"  the original software rules (default, unchanged)
  rules="hls"  the rules of block_matching/block_matching.cpp (21 Dec, commit 417b049):
               every 4th pixel, raster candidate order from (-r,-r), (0,0) may be confident.
               Defaults: max-min contrast >= 16, gap >= 64, best SAD <= 1536, radius 3.
               All four can be set from software through config_word (pack_settings()).

Full-search block matching with SAD, integer arithmetic only, so the HLS
version can be checked bit-exactly against it. Needs only NumPy; runs on
the PC and on the PYNQ (Python 3.6).
"""
import colorsys
import numpy as np

DS = 4        # downsample factor: 1280x720 -> 320x180
B = 8         # block size in analysis pixels
R = 3         # search radius in analysis pixels
INVALID = 0xFFFF


def to_gray(rgb):
    """rgb: (H, W, 3) uint8, channel order R, G, B. Same weights as the HLS code."""
    r = rgb[..., 0].astype(np.uint32)
    g = rgb[..., 1].astype(np.uint32)
    b = rgb[..., 2].astype(np.uint32)
    return ((77 * r + 150 * g + 29 * b) >> 8).astype(np.uint8)


def box_down(gray, ds=DS):
    """Mean of each ds x ds tile, truncating (sum >> log2(ds*ds))."""
    h, w = gray.shape
    t = gray.reshape(h // ds, ds, w // ds, ds).astype(np.uint32).sum(axis=(1, 3))
    return (t >> int(np.log2(ds * ds))).astype(np.uint8)


# Rules of block_matching.cpp (see block_matching.h)
HLS_MIN_CONTRAST = 16
HLS_MIN_SAD_GAP = 64
HLS_MAX_MEAN_SAD = 24
HLS_MAX_SAD = B * B * HLS_MAX_MEAN_SAD          # 1536
HLS_CONFIDENT_BIT = 16
HLS_NO_MATCH_SAD = 16383                        # hardware value for "no such candidate"
HLS_CONTROL_RUN = 1
HLS_CONTROL_RESET = 2
HLS_CONTROL_CUSTOM_CONFIG = 4                   # use config_word instead of the defaults
HLS_CONFIG_OFFSET = 0x28


def pack_settings(min_contrast=HLS_MIN_CONTRAST, min_gap=HLS_MIN_SAD_GAP,
                  max_mean_sad=HLS_MAX_MEAN_SAD, radius=R):
    """config_word of block_matching.h: bits 7:0 contrast, 21:8 gap, 29:22 max mean SAD, 31:30 radius."""
    if not (0 <= min_contrast <= 255 and 0 <= min_gap <= 16383
            and 0 <= max_mean_sad <= 255 and 0 <= radius <= R):
        raise ValueError("setting out of range")
    return int(min_contrast) | (int(min_gap) << 8) | (int(max_mean_sad) << 22) | (int(radius) << 30)


def unpack_settings(word):
    """Inverse of pack_settings. Returns min_contrast, min_gap, max_mean_sad, radius."""
    word = int(word)
    return word & 0xFF, (word >> 8) & 0x3FFF, (word >> 22) & 0xFF, (word >> 30) & 0x3


def subsample(gray, ds=DS):
    """HLS downsampling: keep the pixel at every ds-th column of every ds-th row."""
    return np.ascontiguousarray(gray[::ds, ::ds])


def hls_candidates(r=R):
    """HLS candidate order: dy from -r to r (outer), dx from -r to r (inner)."""
    return [(u, v) for v in range(-r, r + 1) for u in range(-r, r + 1)]


def candidates(r=R):
    """Candidate order = tie-break order: (0,0) first, then raster over v, u."""
    c = [(0, 0)]
    for v in range(-r, r + 1):
        for u in range(-r, r + 1):
            if (u, v) != (0, 0):
                c.append((u, v))
    return c


def _minus_block_mean(a, nby, nbx, b):
    """Subtract from every b x b block its own mean (block sum >> log2(b*b))."""
    m = a.reshape(nby, b, nbx, b).sum(axis=(1, 3), dtype=np.int32) >> int(np.log2(b * b))
    return a - np.repeat(np.repeat(m, b, axis=0), b, axis=1).astype(np.int16)


def block_flow(prev, cur, b=B, r=R, zero_mean=False, order=None):
    """prev, cur: (H, W) uint8 analysis frames.

    Returns u, v (int8), best, second (uint16 SAD costs), one entry per block.
    S(u,v) = sum over block of |prev(x,y) - cur(x+u, y+v)|.
    zero_mean=True (OPTIONAL, off in the agreed rules): each block and each candidate block
    has its own mean removed first, which makes the match insensitive to brightness changes.
    order: list of (u, v) candidates; the first minimum in this order wins (default candidates(r)).
    second is the second-smallest cost including ties, as in the HLS code;
    INVALID when there is only one candidate.
    """
    h, w = prev.shape
    nby, nbx = h // b, w // b
    p = prev[:nby * b, :nbx * b].astype(np.int16)
    if zero_mean:
        p = _minus_block_mean(p, nby, nbx, b)
    pad = np.zeros((h + 2 * r, w + 2 * r), np.int16)
    pad[r:r + h, r:r + w] = cur
    y0 = np.arange(nby)[:, None] * b
    x0 = np.arange(nbx)[None, :] * b
    cand = candidates(r) if order is None else order
    costs = np.empty((len(cand), nby, nbx), np.uint16)
    for i, (u, v) in enumerate(cand):
        c = pad[r + v:r + v + nby * b, r + u:r + u + nbx * b]
        if zero_mean:
            c = _minus_block_mean(c, nby, nbx, b)
        sad = np.abs(p - c).reshape(nby, b, nbx, b).sum(axis=(1, 3))
        ok = (x0 + u >= 0) & (x0 + b - 1 + u < w) & (y0 + v >= 0) & (y0 + b - 1 + v < h)
        costs[i] = np.where(ok, sad, INVALID)
    idx = costs.argmin(axis=0)                 # first minimum wins
    best = costs.min(axis=0)
    if len(cand) > 1:
        second = np.partition(costs, 1, axis=0)[1]
    else:
        second = np.full_like(best, INVALID)
    cu = np.array([c[0] for c in cand], np.int8)
    cv = np.array([c[1] for c in cand], np.int8)
    return cu[idx], cv[idx], best, second


def contrast(prev, b=B):
    """HLS texture test input: brightest minus darkest pixel of each block."""
    h, w = prev.shape
    nby, nbx = h // b, w // b
    blk = prev[:nby * b, :nbx * b].reshape(nby, b, nbx, b)
    return (blk.max(axis=(1, 3)).astype(np.int16) - blk.min(axis=(1, 3))).astype(np.uint8)


def confident_hls(best, second, con, min_contrast=HLS_MIN_CONTRAST, min_gap=HLS_MIN_SAD_GAP,
                  max_sad=HLS_MAX_SAD):
    """HLS confidence: enough contrast, distinct best match, close match. (0,0) is allowed.
    min_gap = 0 switches the distinct-match test off. With a gap above 0 a block that has
    no second candidate (radius 0) is never confident, as in confident_match().
    The hardware takes max_sad as 64 * max_mean_sad, so only multiples of 64 exist there."""
    best = best.astype(np.int32)
    second = second.astype(np.int32)
    has_second = second < HLS_NO_MATCH_SAD        # a real SAD is at most 64 * 255 = 16320
    distinct = (second - best >= min_gap) & has_second if min_gap > 0 else True
    return (con.astype(np.int32) >= min_contrast) & distinct & (best <= max_sad)


def flow_hls(prev_small, cur_small, min_contrast=HLS_MIN_CONTRAST, min_gap=HLS_MIN_SAD_GAP,
             max_mean_sad=HLS_MAX_MEAN_SAD, radius=R):
    """HLS rules on 320x180 frames already made with subsample(to_gray(...)).
    The four settings are the fields of config_word; the defaults are the hardware defaults."""
    if not 0 <= radius <= R:
        raise ValueError("radius must be 0..%d" % R)
    u, v, best, second = block_flow(prev_small, cur_small, r=radius, order=hls_candidates(radius))
    conf = confident_hls(best, second, contrast(prev_small), min_contrast, min_gap, B * B * max_mean_sad)
    return u, v, conf, best, second


# Common entry point for the test scripts: one rule set, three threshold names.
#   rules="ref": t1 = texture sum, t2 = gap, t3 = max SAD; (0,0) is never shown
#   rules="hls": t1 = max-min contrast, t2 = gap, t3 = max SAD; (0,0) can be confident
RULE_DEFAULTS = {"ref": (128, 32, 2000), "hls": (HLS_MIN_CONTRAST, HLS_MIN_SAD_GAP, HLS_MAX_SAD)}


def prepare(rgb, rules="ref"):
    """Full-resolution RGB -> 320x180 working image under the chosen rules."""
    g = to_gray(rgb)
    return subsample(g) if rules == "hls" else box_down(g)


def analyse(prev_small, cur_small, rules="ref", t1=None, t2=None, t3=None, radius=R):
    """Returns u, v, trusted. trusted = vectors the rule set marks as reliable
    (for "hls" this includes reliable (0,0); use moving() to drop those).
    radius (0..3) is used by rules="hls" only."""
    d1, d2, d3 = RULE_DEFAULTS[rules]
    t1, t2, t3 = (d1 if t1 is None else t1), (d2 if t2 is None else t2), (d3 if t3 is None else t3)
    if rules == "hls":
        u, v, best, second = block_flow(prev_small, cur_small, r=radius, order=hls_candidates(radius))
        return u, v, confident_hls(best, second, contrast(prev_small), t1, t2, t3)
    u, v, best, second = block_flow(prev_small, cur_small)
    return u, v, confident(u, v, best, second, texture(prev_small), t1, t2, t3)


def moving(u, v, trusted):
    """Trusted vectors that are not (0,0): the ones drawn as colour or arrows."""
    return trusted & ((u != 0) | (v != 0))


def encode_snapshot(u, v, conf, older_id=0, newer_id=1):
    """882 words as in block_matching.h: 2 frame IDs, then dx bits 0-7, dy bits 8-15, bit 16 confident."""
    w = ((u.astype(np.int32).ravel() & 0xFF) | ((v.astype(np.int32).ravel() & 0xFF) << 8)
         | (conf.astype(np.int32).ravel() << HLS_CONFIDENT_BIT)).astype(np.uint32)
    return np.concatenate([np.array([older_id, newer_id], np.uint32), w])


def decode_snapshot(words, nby=22, nbx=40):
    """Inverse of encode_snapshot. Returns older_id, newer_id, u, v, confident (block grids)."""
    words = np.asarray(words, np.uint32)
    vec = words[2:2 + nby * nbx]
    u = ((vec & 0xFF).astype(np.int32) ^ 0x80) - 0x80
    v = (((vec >> 8) & 0xFF).astype(np.int32) ^ 0x80) - 0x80
    conf = ((vec >> HLS_CONFIDENT_BIT) & 1).astype(bool)
    return (int(words[0]), int(words[1]), u.reshape(nby, nbx).astype(np.int8),
            v.reshape(nby, nbx).astype(np.int8), conf.reshape(nby, nbx))


def texture(prev, b=B):
    """Sum of |pixel - block mean| per block: low value = flat block."""
    h, w = prev.shape
    nby, nbx = h // b, w // b
    blk = prev[:nby * b, :nbx * b].reshape(nby, b, nbx, b).astype(np.int32)
    mean = blk.sum(axis=(1, 3), keepdims=True) >> int(np.log2(b * b))
    return np.abs(blk - mean).sum(axis=(1, 3)).astype(np.uint16)


def confident(u, v, best, second, tex, t_tex=128, t_amb=32, t_max=2000, edge_reject=False, r=R):
    """True where the vector is shown: textured, unambiguous, good match, moving.

    edge_reject=True (OPTIONAL, off in the agreed rules): a vector on the rim of the search
    window (|u| = r or |v| = r) is not shown; it usually means the true motion is out of range.
    """
    ok = ((tex >= t_tex) & (second.astype(np.int32) - best >= t_amb)
          & (best <= t_max) & ((u != 0) | (v != 0)))
    if edge_reject:
        ok &= (np.abs(u.astype(np.int32)) < r) & (np.abs(v.astype(np.int32)) < r)
    return ok


def make_lut(r=R):
    """Colour per (u, v): hue = direction, brightness = speed. Index [v+r][u+r]."""
    lut = np.zeros((2 * r + 1, 2 * r + 1, 3), np.uint8)
    for v in range(-r, r + 1):
        for u in range(-r, r + 1):
            hue = (np.arctan2(v, u) / (2 * np.pi)) % 1.0
            val = min(1.0, 0.4 + 0.6 * np.hypot(u, v) / r)
            lut[v + r, u + r] = [int(255 * x) for x in colorsys.hsv_to_rgb(hue, 1.0, val)]
    return lut


def write_lut_header(path, r=R):
    """C header for the HLS side, so both sides use the same colours (0x00BBGGRR)."""
    lut = make_lut(r)
    n = 2 * r + 1
    rows = []
    for v in range(n):
        rows.append("    " + ", ".join(
            "0x%06X" % ((int(lut[v, u, 2]) << 16) | (int(lut[v, u, 1]) << 8) | int(lut[v, u, 0]))
            for u in range(n)))
    with open(path, "w") as f:
        f.write("// FLOW_LUT[(v+R)*%d + (u+R)], generated by of_ref.py\n" % n)
        f.write("static const unsigned int FLOW_LUT[%d] = {\n%s\n};\n" % (n * n, ",\n".join(rows)))


def render(rgb, u, v, valid, lut, ds=DS, b=B, r=R):
    """Blend the block colour 50/50 onto the full-resolution frame."""
    k = ds * b
    nby, nbx = valid.shape
    out = np.ascontiguousarray(rgb).copy()
    if not valid.any():
        return out
    col = lut[v[valid].astype(np.int32) + r, u[valid].astype(np.int32) + r]   # (n, 3), shown blocks only
    if nbx * k == out.shape[1]:
        # View the frame as blocks and touch only the shown ones (work ~ number of shown blocks).
        blk = out[:nby * k].reshape(nby, k, nbx, k, 3).transpose(0, 2, 1, 3, 4)
        sel = blk[valid].astype(np.uint16)                                   # (n, k, k, 3)
        blk[valid] = ((sel + col[:, None, None, :]) >> 1).astype(np.uint8)
    else:
        for (by, bx), c in zip(np.argwhere(valid), col):
            reg = out[by * k:(by + 1) * k, bx * k:(bx + 1) * k]
            reg[:] = ((reg.astype(np.uint16) + c) >> 1).astype(np.uint8)
    return out


def flow_between(rgb_prev, rgb_cur, ds=DS, b=B, r=R, zero_mean=False, edge_reject=False,
                 rules="ref", **thresholds):
    """Convenience: full-resolution RGB frames in, block vectors and mask out.

    ds, b, r default to the project settings; thresholds are t_tex, t_amb, t_max.
    zero_mean and edge_reject are the two optional improvements (both off by default).
    rules="hls" follows block_matching.cpp instead with its default settings (r is the
    search radius 0..3; the other options are ignored). Use flow_hls() for other settings.
    """
    if rules == "hls":
        u, v, conf, _, _ = flow_hls(subsample(to_gray(rgb_prev)), subsample(to_gray(rgb_cur)), radius=r)
        return u, v, conf
    if rules != "ref":
        raise ValueError("rules must be 'ref' or 'hls'")
    a = box_down(to_gray(rgb_prev), ds)
    c = box_down(to_gray(rgb_cur), ds)
    u, v, best, second = block_flow(a, c, b, r, zero_mean)
    return u, v, confident(u, v, best, second, texture(a, b), edge_reject=edge_reject, r=r, **thresholds)


def _selftest():
    rng = np.random.RandomState(0)
    big = rng.randint(0, 256, (720 // 16 + 4, 1280 // 16 + 4, 3)).astype(np.uint8)
    big = np.repeat(np.repeat(big, 16, axis=0), 16, axis=1)       # 16-px texture
    f0 = big[32:32 + 720, 32:32 + 1280]
    results = []
    for du, dv in [(2, -1), (-3, 0), (0, 3), (1, 1)]:
        # content moves by (du, dv) analysis pixels = (4*du, 4*dv) original pixels
        f1 = big[32 - DS * dv:32 - DS * dv + 720, 32 - DS * du:32 - DS * du + 1280]
        u, v, valid = flow_between(f0, f1)
        inner = (slice(1, -1), slice(1, -1))
        ok = (u[inner] == du) & (v[inner] == dv)
        results.append((du, dv, float(ok.mean()), float(valid[inner].mean())))
        print("shift (%2d,%2d): correct %.1f%%, shown %.1f%% of inner blocks"
              % (du, dv, 100 * ok.mean(), 100 * valid[inner].mean()))
    u, v, valid = flow_between(f0, f0)
    print("no motion: non-zero vectors %d, shown %d" % (int(((u != 0) | (v != 0)).sum()), int(valid.sum())))
    out = render(f0, u, v, valid, make_lut())
    print("render output", out.shape, out.dtype, "blocks", u.shape)
    import time
    t0 = time.perf_counter()
    for _ in range(10):
        flow_between(f0, f1)
    print("PC speed: %.1f flow updates/s" % (10 / (time.perf_counter() - t0)))


if __name__ == "__main__":
    _selftest()

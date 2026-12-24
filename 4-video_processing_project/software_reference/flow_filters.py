"""Display filters for the vectors of one snapshot.

They use only what a snapshot holds (dx, dy and the trusted bit of each of the 40 x 22
blocks), so they run in Python on the board and need no change in the hardware.
Needs only NumPy.

  rim_ok        hides vectors on the rim of the search window
  neighbour_ok  hides vectors that fewer than 3 of the 8 neighbouring blocks agree with
  temporal_ok   hides vectors that differ from the same block's vector in the previous snapshot
Measured effect on the hardware-rule vectors: postfilter_study.py, results/postfilter_hls.csv.
"""
import numpy as np


def rim_ok(dx, dy, radius=3):
    """True where the vector is NOT on the rim of the search window.

    Motion larger than the search range usually ends on the rim (|dx| or |dy| equal to the
    radius), so these vectors are often wrong. The price: real motion of exactly `radius`
    units is hidden too. With radius 0 there is no rim and everything passes."""
    if radius <= 0:
        return np.ones(np.shape(dx), bool)
    return (np.abs(dx.astype(np.int32)) < radius) & (np.abs(dy.astype(np.int32)) < radius)


def neighbour_ok(dx, dy, min_agree=3, tol=1):
    """True where at least `min_agree` of the 8 neighbours have a vector within `tol` in dx and dy.

    All blocks take part as neighbours, trusted or not. Blocks on the image border have
    fewer neighbours, so they need the same number of agreeing ones out of 5 (edge) or 3 (corner)."""
    u, v = dx.astype(np.int32), dy.astype(np.int32)
    pu = np.pad(u, 1, mode="constant", constant_values=99)
    pv = np.pad(v, 1, mode="constant", constant_values=99)
    h, w = u.shape
    n = np.zeros(u.shape, np.int32)
    for oy in (-1, 0, 1):
        for ox in (-1, 0, 1):
            if oy or ox:
                n += ((np.abs(pu[1 + oy:1 + oy + h, 1 + ox:1 + ox + w] - u) <= tol)
                      & (np.abs(pv[1 + oy:1 + oy + h, 1 + ox:1 + ox + w] - v) <= tol))
    return n >= min_agree


def temporal_ok(dx, dy, prev_dx, prev_dy, tol=1):
    """True where the vector is within `tol` of the same block's vector in the previous snapshot.

    Only meaningful when the two snapshots describe consecutive frame pairs. Motion that
    changes by more than `tol` from one frame to the next is hidden."""
    return ((np.abs(dx.astype(np.int32) - prev_dx) <= tol)
            & (np.abs(dy.astype(np.int32) - prev_dy) <= tol))


def moving(dx, dy, shown):
    """Shown blocks with a non-zero vector: the ones drawn as arrows."""
    return shown & ((dx != 0) | (dy != 0))


class DisplayFilter:
    """Combines the filters above. Call it once per snapshot, in order.

    rim, neighbours, temporal  switch each filter on or off (they can be changed at any time)
    radius                     the search radius the hardware is using (for the rim filter)
    """

    def __init__(self, rim=True, neighbours=True, temporal=False, radius=3):
        self.rim = rim
        self.neighbours = neighbours
        self.temporal = temporal
        self.radius = radius
        self._prev = None

    def reset(self):
        self._prev = None

    def __call__(self, dx, dy, trusted):
        """Returns the blocks to show (boolean array)."""
        shown = trusted.copy()
        if self.rim:
            shown &= rim_ok(dx, dy, self.radius)
        if self.neighbours:
            shown &= neighbour_ok(dx, dy)
        if self.temporal and self._prev is not None:
            shown &= temporal_ok(dx, dy, *self._prev)
        self._prev = (dx.astype(np.int32), dy.astype(np.int32))
        return shown

"""Software model of the arrow drawing that the flow_overlay block does in hardware.

One picture of 32 x 32 pixels is drawn over every block that is marked as shown:
  yellow arrow with a black edge   moving block, pointing where the content moves
  blue dot                         block with vector (0, 0)
  nothing                          block not shown
The input words are those of the block-matching snapshot (dx bits 0-7, dy bits 8-15,
shown bit 16), so a filtered snapshot can be used as it is.

The hardware table (flow_overlay/arrow_shapes.h) is generated from SHAPES, and the hardware
output is compared with draw(). It is also what the PC emulator shows as the monitor picture.
The arrow gets longer with the speed but is not to scale: it has to stay inside its block.

Needs only NumPy.  Test: python overlay_model.py --selftest   Picture: --sheet OUT.png
"""
import numpy as np

SIZE = 32                                   # one block covers 32 x 32 video pixels
ROWS, COLS = 22, 40
MAX_STEP = 3                                # vectors up to +-3 steps have a picture
NOTHING, EDGE, ARROW, DOT = 0, 1, 2, 3      # what a pixel of a picture is
COLOUR = np.array([(0, 0, 0), (0, 0, 0), (255, 255, 0), (0, 140, 255)], np.uint8)
SHOWN_BIT = 16


def make_shape(a, b):
    """Picture for the vector (a, b), a and b from 0 to MAX_STEP (right and down)."""
    y, x = np.mgrid[0:SIZE, 0:SIZE] - (SIZE - 1) / 2.0          # pixel centres, block centre = (0, 0)
    speed = np.hypot(a, b)
    if speed == 0:
        ink, code = np.hypot(x, y) <= 2.6, DOT
    else:
        ux, uy = a / speed, b / speed
        along, across = x * ux + y * uy, np.abs(y * ux - x * uy)
        half = (11.0 + 5.0 * (speed - 1)) / 2                   # 11 pixels long at 1 step, 27 at (3, 3)
        head = 7.0
        shaft = (along >= -half) & (along <= half - head + 1) & (across <= 1.6)
        tip = (along >= half - head) & (along <= half) & (across <= 0.75 * (half - along) + 0.4)
        ink, code = shaft | tip, ARROW
    wide = np.pad(ink, 1, mode="constant")
    near = np.zeros_like(ink)
    for oy in (0, 1, 2):
        for ox in (0, 1, 2):
            near |= wide[oy:oy + SIZE, ox:ox + SIZE]
    return np.where(ink, code, np.where(near, EDGE, NOTHING)).astype(np.uint8)


# SHAPES[b, a]: only right/down vectors are stored; the others are mirror images
SHAPES = np.array([[make_shape(a, b) for a in range(MAX_STEP + 1)] for b in range(MAX_STEP + 1)])


def picture(dx, dy):
    """Picture for any vector; empty for vectors longer than MAX_STEP."""
    if abs(dx) > MAX_STEP or abs(dy) > MAX_STEP:
        return np.zeros((SIZE, SIZE), np.uint8)
    p = SHAPES[abs(dy), abs(dx)]
    return p[::-1 if dy < 0 else 1, ::-1 if dx < 0 else 1]


def draw(frame, words):
    """Returns a copy of `frame` (720 x 1280 x 3 or 4, RGB first) with the 880 words drawn on it."""
    out = np.array(frame, copy=True)
    words = np.asarray(words, np.uint32).reshape(ROWS, COLS)
    for r, c in zip(*np.nonzero((words >> SHOWN_BIT) & 1)):
        w = int(words[r, c])
        dx, dy = ((w & 0xFF) ^ 0x80) - 0x80, (((w >> 8) & 0xFF) ^ 0x80) - 0x80
        p = picture(dx, dy)
        block = out[r * SIZE:(r + 1) * SIZE, c * SIZE:(c + 1) * SIZE, :3]
        block[p != NOTHING] = COLOUR[p[p != NOTHING]]
    return out


def selftest():
    for b in range(MAX_STEP + 1):
        for a in range(MAX_STEP + 1):
            p = SHAPES[b, a]
            border = np.concatenate([p[0], p[-1], p[:, 0], p[:, -1]])
            assert not (border >= ARROW).any(), "the arrow must stay inside its block, with its edge"
            y, x = np.nonzero(p == (ARROW if a or b else DOT))
            if a == 0:
                assert (p == p[:, ::-1]).all()                  # no left/right preference
            if b == 0:
                assert (p == p[::-1]).all()
            if a or b:                                          # pointed at the front, blunt at the back
                along = ((x - 15.5) * a + (y - 15.5) * b) / np.hypot(a, b)
                assert (along > along.max() - 1.2).sum() < (along < along.min() + 1.2).sum(), (a, b)
    frame = np.full((720, 1280, 3), 77, np.uint8)
    words = np.zeros(ROWS * COLS, np.uint32)
    assert (draw(frame, words) == frame).all()
    words[41] = (1 << SHOWN_BIT) | (2 << 8) | 0xFD              # row 1, column 1: dx = -3, dy = 2
    words[42] = (2 << 8) | 0xFD                                 # the same, not shown
    words[43] = (1 << SHOWN_BIT) | 5                            # too long: no picture
    out = draw(frame, words)
    changed = (out != frame).any(-1)
    assert changed[32:64, 32:64].any() and changed.sum() == changed[32:64, 32:64].sum()
    assert (out[32:64, 32:64][picture(-3, 2) == ARROW] == (255, 255, 0)).all()
    assert (picture(-3, 2) == SHAPES[2, 3][:, ::-1]).all()
    print("selftest passed")


def sheet(path, zoom=4):
    """All 49 pictures on gray, for a look at the shapes."""
    n = 2 * MAX_STEP + 1
    img = np.full((n * SIZE, n * SIZE, 3), 120, np.uint8)
    for dy in range(-MAX_STEP, MAX_STEP + 1):
        for dx in range(-MAX_STEP, MAX_STEP + 1):
            p = picture(dx, dy)
            r, c = (dy + MAX_STEP) * SIZE, (dx + MAX_STEP) * SIZE
            img[r:r + SIZE, c:c + SIZE][p != NOTHING] = COLOUR[p[p != NOTHING]]
    img[::SIZE] = 90
    img[:, ::SIZE] = 90
    img = img.repeat(zoom, axis=0).repeat(zoom, axis=1)
    from gen_test import imwrite_rgb
    imwrite_rgb(path, img)
    print("saved:", path)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--sheet", metavar="OUT.png")
    a = ap.parse_args()
    if a.sheet:
        sheet(a.sheet)
    else:
        selftest()

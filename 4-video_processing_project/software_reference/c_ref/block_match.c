/* Software version of the hardware block matcher, in plain C.
 *
 * Computes the same 880 result words as block_matching.cpp and as flow_hls() in of_ref.py:
 * 320x180 grey image from every 4th pixel, 8x8 blocks, sum of absolute differences,
 * candidates dy = -r..r (outer), dx = -r..r (inner), the first smallest one wins.
 * It is the software baseline for the speed comparison: bench.py --impl c.
 *
 * Build (c_flow.py does this):  gcc -O3 -shared -fPIC -o libblock_match.so block_match.c
 * No library calls, no SIMD intrinsics: the compiler may vectorise the loops.
 */
#include <stdint.h>

#define FRAME_W 1280
#define W 320
#define H 180
#define B 8
#define NBX 40
#define NBY 22
#define NO_SAD 0xFFFF
#define NO_MATCH_SAD 16383

/* 1280x720 frame, `channels` bytes per pixel (3 = RGB, 4 = RGBA), red first
 * -> grey value of every 4th pixel of every 4th row. */
void bm_small(const uint8_t *frame, int channels, uint8_t *small)
{
    int x, y;
    for (y = 0; y < H; y++) {
        const uint8_t *row = frame + (long)(4 * y) * FRAME_W * channels;
        uint8_t *out = small + y * W;
        for (x = 0; x < W; x++) {
            const uint8_t *p = row + 4 * x * channels;
            out[x] = (uint8_t)((77 * p[0] + 150 * p[1] + 29 * p[2]) >> 8);
        }
    }
}

static unsigned sad_block(const uint8_t *a, const uint8_t *b)
{
    unsigned sum = 0;
    int x, y;
    for (y = 0; y < B; y++) {
        for (x = 0; x < B; x++) {
            int d = (int)a[x] - (int)b[x];
            sum += (unsigned)(d < 0 ? -d : d);
        }
        a += W;
        b += W;
    }
    return sum;
}

/* prev, cur: 320x180 grey images (older and newer frame).
 * words: 880 results, row by row: bits 7:0 dx, 15:8 dy (signed), bit 16 trusted.
 * best, second: optional (may be NULL), the two smallest sums per block. */
void bm_flow(const uint8_t *prev, const uint8_t *cur,
             int min_contrast, int min_gap, int max_mean_sad, int radius,
             uint32_t *words, uint16_t *best_out, uint16_t *second_out)
{
    int bx, by, u, v, x, y;
    const unsigned max_sad = (unsigned)(B * B * max_mean_sad);

    for (by = 0; by < NBY; by++) {
        for (bx = 0; bx < NBX; bx++) {
            const uint8_t *ref = prev + by * B * W + bx * B;
            unsigned best = NO_SAD, second = NO_SAD;
            int best_u = -radius, best_v = -radius;
            int lo = 255, hi = 0, trusted;

            for (y = 0; y < B; y++)
                for (x = 0; x < B; x++) {
                    int p = ref[y * W + x];
                    if (p < lo) lo = p;
                    if (p > hi) hi = p;
                }

            for (v = -radius; v <= radius; v++) {
                int cy = by * B + v;
                if (cy < 0 || cy + B > H)
                    continue;                       /* candidate outside the image */
                for (u = -radius; u <= radius; u++) {
                    int cx = bx * B + u;
                    unsigned s;
                    if (cx < 0 || cx + B > W)
                        continue;
                    s = sad_block(ref, cur + cy * W + cx);
                    if (s < best) {                 /* strictly smaller: the first minimum wins */
                        second = best;
                        best = s;
                        best_u = u;
                        best_v = v;
                    } else if (s < second) {        /* an equal sum counts as second-best */
                        second = s;
                    }
                }
            }

            trusted = (hi - lo) >= min_contrast && best <= max_sad;
            if (min_gap > 0)
                trusted = trusted && second < NO_MATCH_SAD && (int)(second - best) >= min_gap;

            words[by * NBX + bx] = ((uint32_t)best_u & 0xFF) | (((uint32_t)best_v & 0xFF) << 8)
                                   | ((uint32_t)(trusted ? 1 : 0) << 16);
            if (best_out)
                best_out[by * NBX + bx] = (uint16_t)best;
            if (second_out)
                second_out[by * NBX + bx] = (uint16_t)second;
        }
    }
}

// Self-checking test of flow_overlay(). Every pixel that comes out is compared with a plain C++
// description of what should be there. Most tests use short frames: a frame start resets the position.
#include "flow_overlay.h"
#include "arrow_shapes.h"
#include <cstdlib>
#include <iostream>
#include <vector>

struct Bench {
    uint32_t arrows[2 * MAP_WORDS] = {};
    uint32_t control = 0, status = 0;
    // what the hardware should be doing
    uint32_t in_use = 0, frames = 0;
    int x = 0, y = 0;
    pixel_stream src, dst;
    std::vector<uint32_t> out;                      // pictures that came out, one word per pixel
};

static int failures = 0;
static void check(bool ok, const char *what, int x, int y)
{
    if (ok) return;
    if (++failures <= 10) std::cerr << "FAIL: " << what << " at x " << x << ", y " << y << "\n";
}

static uint32_t noise(uint32_t i) { i ^= i << 13; i ^= i >> 17; i ^= i << 5; return i * 2654435761u; }

static uint32_t vector_word(int dx, int dy, bool shown = true)
{
    return (uint32_t(dx) & 0xFF) | ((uint32_t(dy) & 0xFF) << 8) | (shown ? 1u << SHOWN_BIT : 0u);
}

// The specification: which colour does the pixel at (x, y) get
static uint32_t expected_pixel(const Bench &b, uint32_t in)
{
    if (!(b.in_use & CONTROL_SHOW) || b.x >= 1280 || b.y >= 22 * 32) return in;
    const uint32_t word = b.arrows[(b.in_use & CONTROL_MAP ? MAP_WORDS : 0) + (b.y / 32) * 40 + b.x / 32];
    const int dx = int8_t(word & 0xFF), dy = int8_t((word >> 8) & 0xFF);
    if (!((word >> 16) & 1) || std::abs(dx) > 3 || std::abs(dy) > 3) return in;
    const int px = dx < 0 ? 31 - b.x % 32 : b.x % 32, py = dy < 0 ? 31 - b.y % 32 : b.y % 32;
    switch (ARROW_SHAPES[((std::abs(dy) * 4 + std::abs(dx)) * 32 + py) * 32 + px].to_uint()) {
    case INK_EDGE: return (in & 0xFF000000u) | 0x000000u;           // black
    case INK_ARROW: return (in & 0xFF000000u) | 0x00FFFFu;          // yellow: red and green 255
    case INK_DOT: return (in & 0xFF000000u) | 0xFF8C00u;            // blue: 0, 140, 255
    default: return in;
    }
}

static void send(Bench &b, bool first, bool last, uint32_t seed)
{
    pixel_t p, q;
    const uint32_t r = noise(seed + 1);
    p.data = noise(r);
    p.keep = r & 15; p.strb = (r >> 4) & 15; p.id = (r >> 8) & 1; p.dest = (r >> 9) & 1;
    p.user = first; p.last = last;
    if (first) { b.x = b.y = 0; b.in_use = b.control & 3; ++b.frames; }
    const uint32_t want = expected_pixel(b, p.data.to_uint());
    b.src.write(p);
    flow_overlay(b.src, b.dst, b.control, b.status, b.arrows);
    b.dst.read(q);
    check(q.data.to_uint() == want, "pixel colour", b.x, b.y);
    check(q.user == p.user && q.last == p.last && q.keep == p.keep && q.strb == p.strb && q.id == p.id &&
          q.dest == p.dest, "stream flags", b.x, b.y);
    check(b.status == ((b.frames & 0xFFFFFF) << 8 | b.in_use), "status", b.x, b.y);
    b.out.push_back(q.data.to_uint());
    if (last) { b.x = 0; ++b.y; } else ++b.x;
}

static void send_frame(Bench &b, int lines, int columns = 1280, bool mark_line_ends = true)
{
    static uint32_t seed = 0;
    b.out.clear();
    for (int y = 0; y < lines; ++y)
        for (int x = 0; x < columns; ++x)
            send(b, x == 0 && y == 0, mark_line_ends && x == columns - 1, ++seed);
}

// Number of yellow pixels in one row or column of the block at the top left
static int yellow(const Bench &b, int position, bool column)
{
    int n = 0;
    for (int i = 0; i < 32; ++i) n += (b.out[column ? i * 1280 + position : position * 1280 + i] & 0xFFFFFF) == 0x00FFFF;
    return n;
}

// Arrows must point the right way: narrow end first. Does not use the picture table.
static void test_directions(Bench &b)
{
    const int directions[4][2] = {{3, 0}, {-3, 0}, {0, 3}, {0, -3}};
    b.control = CONTROL_SHOW;
    for (const auto &d : directions) {
        b.arrows[0] = vector_word(d[0], d[1]);
        send_frame(b, 32);
        int first = -1, last = -1;
        for (int i = 0; i < 32; ++i)
            if (yellow(b, i, d[0] != 0)) { if (first < 0) first = i; last = i; }
        const bool positive = d[0] + d[1] > 0;
        const int tip = positive ? last : first, tail = positive ? first : last;
        check(first >= 0 && yellow(b, tip, d[0] != 0) < yellow(b, tail, d[0] != 0), "arrow direction", d[0], d[1]);
    }
    std::cout << "tested: arrows point right, left, down and up as the vector says\n";
}

static void test_all_vectors(Bench &b)
{
    for (int i = 0; i < ARROW_COUNT; ++i) {
        const uint32_t r = noise(i + 77);
        b.arrows[i] = i < 49 ? vector_word(i % 7 - 3, i / 7 - 3)                          // every picture
                    : i < 98 ? vector_word(i % 7 - 3, (i - 49) / 7 - 3, false)            // the same, not shown
                    : i < 120 ? vector_word(i % 2 ? 4 : -128, i % 3 ? 0 : -4)             // too long
                    : vector_word(int(r % 7) - 3, int((r >> 8) % 7) - 3, (r >> 16) & 1) | (r & 0xFFFE0000u);
        b.arrows[MAP_WORDS + i] = vector_word(int((r >> 4) % 7) - 3, int((r >> 12) % 7) - 3, (r >> 20) & 1);
    }
    b.control = CONTROL_SHOW;
    send_frame(b, 720);
    b.control = CONTROL_SHOW | CONTROL_MAP;
    send_frame(b, 720);
    std::cout << "tested: two full frames, all 49 vectors, both maps, bits 17-31 ignored\n";
}

static void test_switching(Bench &b)
{
    // control is written in the middle of a frame; send() expects it to count from the next frame only
    const uint32_t values[] = {0, CONTROL_SHOW, CONTROL_SHOW | CONTROL_MAP, CONTROL_MAP, CONTROL_SHOW, 0};
    for (uint32_t value : values) {
        send_frame(b, 20);
        b.control = value;
        for (int i = 0; i < 30 * 1280; ++i) send(b, false, i % 1280 == 1279, i + 5000000);
    }
    send_frame(b, 40);
    std::cout << "tested: settings change at a frame start only, and 0 leaves the video unchanged\n";
}

static void test_wrong_sizes(Bench &b)
{
    b.control = CONTROL_SHOW;
    send_frame(b, 40, 1000);                        // short lines
    send_frame(b, 3, 5000, false);                  // no line ends at all
    send_frame(b, 1100, 64);                        // too many lines
    send_frame(b, 50, 1500);                        // long lines
    send_frame(b, 40);                              // a good frame is right again
    std::cout << "tested: wrong frame sizes draw nothing outside the grid and do not disturb the next frame\n";
}

int main()
{
    static Bench b;
    test_directions(b);
    test_all_vectors(b);
    test_switching(b);
    test_wrong_sizes(b);
    std::cout << (failures ? "FAILED, wrong values: " : "ALL TESTS PASSED, wrong values: ") << failures << "\n";
    return failures ? 1 : 0;
}

#include "block_matching.h"
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <string>

#include <algorithm>
#include <array>
#include <limits>

// Software-only images and results, with no streams, packed vectors or pipeline state
using GrayFrame = std::array<std::array<uint8_t, WORK_WIDTH>, WORK_HEIGHT>;

struct ReferenceMatch {
    int dx = 0, dy = 0;
    int best_sad = std::numeric_limits<int>::max();
    int second_sad = std::numeric_limits<int>::max();
    bool confident = false;
    bool show_motion = false;
};

// Match one complete block whose top-left pixel is (origin_x, origin_y) in the older image
// A positive dx searches to the right in the newer image, and a positive dy searches down
// These coordinates and displacements are in the smaller grayscale image
static ReferenceMatch match_block_reference(const GrayFrame &older_frame, const GrayFrame &newer_frame,
                                            int origin_x, int origin_y)
{
    ReferenceMatch match;
    int darkest = 255;
    int brightest = 0;
    for (int row = 0; row < BLOCK_SIZE; ++row) {
        for (int column = 0; column < BLOCK_SIZE; ++column) {
            int pixel = older_frame[origin_y + row][origin_x + column];
            darkest = std::min(darkest, pixel);
            brightest = std::max(brightest, pixel);
        }
    }

    // Sweep dy from top to bottom and dx from left to right, keeping the first tie
    for (int dy = -SEARCH_RADIUS; dy <= SEARCH_RADIUS; ++dy) {
        for (int dx = -SEARCH_RADIUS; dx <= SEARCH_RADIUS; ++dx) {
            int candidate_x = origin_x + dx;
            int candidate_y = origin_y + dy;
            if (candidate_x < 0 || candidate_y < 0 ||
                candidate_x + BLOCK_SIZE > WORK_WIDTH || candidate_y + BLOCK_SIZE > WORK_HEIGHT) {
                continue; // Only compare blocks that fit entirely inside the newer image
            }

            int sad = 0;
            for (int row = 0; row < BLOCK_SIZE; ++row) {
                for (int column = 0; column < BLOCK_SIZE; ++column) {
                    int older_pixel = older_frame[origin_y + row][origin_x + column];
                    int newer_pixel = newer_frame[candidate_y + row][candidate_x + column];
                    sad += std::abs(older_pixel - newer_pixel);
                }
            }

            if (sad < match.best_sad) {
                match.second_sad = match.best_sad;
                match.best_sad = sad;
                match.dx = dx;
                match.dy = dy;
            } else if (sad < match.second_sad) {
                // An equal best score becomes the runner-up, making the match ambiguous
                match.second_sad = sad;
            }
        }
    }

    bool enough_contrast = brightest - darkest >= MIN_CONTRAST;
    bool distinct_match = match.second_sad - match.best_sad >= MIN_SAD_GAP;
    bool close_match = match.best_sad <= BLOCK_SIZE * BLOCK_SIZE * MAX_MEAN_SAD;
    match.confident = enough_contrast && distinct_match && close_match;
    bool moving = match.dx != 0 || match.dy != 0;
    match.show_motion = match.confident && moving;
    return match;
}

using ReferenceMap = std::array<ReferenceMatch, BLOCK_COUNT>;

static ReferenceMap match_frame_reference(const GrayFrame &older_frame, const GrayFrame &newer_frame)
{
    ReferenceMap map;
    for (int block_y = 0; block_y < BLOCK_ROWS; ++block_y) {
        for (int block_x = 0; block_x < BLOCK_COLS; ++block_x) {
            map[block_y * BLOCK_COLS + block_x] = match_block_reference(
                older_frame, newer_frame, block_x * BLOCK_SIZE, block_y * BLOCK_SIZE);
        }
    }
    return map;
}

// Independently describe the visible result, including the incomplete bottom block row
// Keep display arithmetic here separate from visualize() so changes to either are caught
static uint32_t expected_pixel(uint32_t input, const ReferenceMap &map, bool map_ready, int x, int y)
{
    if (!map_ready || y >= BLOCK_ROWS * VIDEO_BLOCK_SIZE) return input;
    const ReferenceMatch &match = map[(y / VIDEO_BLOCK_SIZE) * BLOCK_COLS + x / VIDEO_BLOCK_SIZE];
    if (!match.show_motion) return input;
    int red = int(input & 255) / 2 + 64 + 16 * match.dx;
    int green = int((input >> 8) & 255) / 2 + 64 + 16 * match.dy;
    int blue = int((input >> 16) & 255) / 2 + 32;
    return (input & 0xFF000000u) | uint32_t(red) | (uint32_t(green) << 8) | (uint32_t(blue) << 16);
}

static void check(bool passed, const char *what, int frame, int x, int y)
{
    if (!passed) {
        std::cerr << "FAIL: " << what << " at frame " << frame
                  << ", pixel (" << x << ", " << y << ")\n";
        std::exit(1);
    }
}

// Make the same noisy texture on every run so blocks have a clear pattern to match
// The hex constants are just fixed hash-mixing choices, not hardware parameters
static unsigned texture(int x, int y)
{
    if (x < 0 || x >= WORK_WIDTH || y < 0 || y >= WORK_HEIGHT) return 0;
    uint32_t value = uint32_t(x) * 0x1f123bb5u ^ uint32_t(y) * 0x05491333u;
    value ^= value >> 16; // Mix the upper and lower halves of the 32-bit value
    value *= 0x45d9f3bu;
    return 24 + ((value ^ (value >> 16)) % 208); // 24 + [0,207] gives intensities from 24 to 231
}

static pixel_t make_pixel(uint32_t rgb, int x, int y, int width)
{
    pixel_t pixel;
    pixel.data = rgb | 0xA5000000u; // Use 0xA5 as a recognisable upper byte and check it survives
    pixel.user = x == 0 && y == 0;
    pixel.last = x == width - 1;
    pixel.keep = pixel.strb = 0xF; // Binary 1111 marks all four bytes as valid
    pixel.id = x & 1; // Alternate the ID so accidental changes are easier to catch
    pixel.dest = y & 1; // Alternate the destination between rows for the same reason
    return pixel;
}

static pixel_t transfer(pixel_stream &src, pixel_stream &dst, pixel_t input,
                        uint32_t mode, int frame, int x, int y)
{
    src.write(input);
    block_matching(src, dst, mode);
    check(!dst.empty(), "missing output", frame, x, y);
    pixel_t output = dst.read();
    check(src.empty() && dst.empty(), "stream count", frame, x, y);
    bool same_markers = output.user == input.user && output.last == input.last &&
                        output.keep == input.keep && output.strb == input.strb &&
                        output.id == input.id && output.dest == input.dest;
    check(same_markers, "stream markers", frame, x, y);
    check(output.data.range(31, 24) == input.data.range(31, 24), "upper byte", frame, x, y);
    return output;
}

static void test_modes(pixel_stream &src, pixel_stream &dst, bool interfaces_only)
{
    // 4 x 3 is just a small test size, deliberately different from the expected 720p frame
    // Frame -1 in a failure message means one of these mode checks
    constexpr int width = 4;
    constexpr int height = 3;
    const uint32_t modes[] = {MODE_BYPASS, MODE_INVERT, MODE_FLOW, MODE_FLOW | MODE_RESET};
    for (uint32_t mode : modes) {
        for (int y = 0; y < height; ++y) {
            for (int x = 0; x < width; ++x) {
                // Give each pixel a different value so ordering and inversion errors show up
                pixel_t input = make_pixel(0x123400u + width * y + x, x, y, width);
                uint32_t expected_mode = mode;
                uint32_t control = mode;
                if (interfaces_only) {
                    // The cosim register driver runs independently of the stream
                    // Keep one setting and send a few pixels without SOF while the write finishes
                    control = MODE_INVERT;
                    expected_mode = MODE_INVERT;
                    if (mode == MODE_BYPASS) {
                        input.user = 0;
                        expected_mode = MODE_BYPASS;
                    }
                } else if (!input.user) {
                    // Changing the register halfway through a frame must wait until the next SOF
                    control ^= MODE_INVERT;
                }
                pixel_t output = transfer(src, dst, input, control, -1, x, y);
                uint32_t expected = input.data.to_uint();
                if (expected_mode & MODE_INVERT) expected ^= 0x00FFFFFFu; // Only the three RGB bytes should flip
                check(output.data == expected, "mode and SOF latching", -1, x, y);
            }
        }
    }
}

static unsigned frame_pixel(int frame, int x, int y)
{
    // Shifts are in the smaller working image, where +x is right and +y is down
    // Frames 0 to 1 move right two and up one, frames 1 to 2 stay still, then left three and down three
    // These are chosen test motions, including both ends of the search range
    const int shifts_x[] = {0, 2, 2, -1};
    const int shifts_y[] = {0, -1, -1, 2};
    if (frame >= 4) return 96; // From frame 4 onward use an arbitrary flat gray, which has no texture to match
    return texture(x / DOWNSAMPLE - shifts_x[frame], y / DOWNSAMPLE - shifts_y[frame]);
}

// Return true when this pixel checked a motion vector at a block centre
static bool check_motion(pixel_t input, pixel_t output, int frame, int x, int y)
{
    const int block_width = VIDEO_BLOCK_SIZE;
    bool startup = frame < 3; // Two frames to capture the pair, then one frame to search it
    bool no_motion = frame == 4 || frame >= 6; // Frame 4 displays the still pair, frames 6 and 7 have unreliable matches
    bool incomplete_block = y >= BLOCK_ROWS * block_width;
    if (startup || no_motion || incomplete_block) {
        check(output.data == input.data, "expected unchanged pixel", frame, x, y);
    }

    bool motion_frame = frame == 3 || frame == 5; // The two known shifts become visible in these frames
    bool block_centre = x % block_width == block_width / 2 &&
                        y % block_width == block_width / 2;
    // Skip one block at each edge because its shifted pixels can fall outside the image
    bool interior_block = x >= block_width && x < (BLOCK_COLS - 1) * block_width &&
                          y >= block_width && y < (BLOCK_ROWS - 1) * block_width;
    if (!motion_frame || !block_centre || !interior_block) return false;

    // Undo the display encoding: colour = gray/2 + 64 + 16*displacement
    // Keep these expected values independent of the implementation so a changed tint is caught
    // 255 masks one byte, shifting by 8 or 16 picks the green or blue byte
    unsigned gray = input.data.range(7, 0).to_uint();
    unsigned rgb = output.data.to_uint();
    int encoded_dx = int(rgb & 255) - int(gray / 2) - 64;
    int encoded_dy = int((rgb >> 8) & 255) - int(gray / 2) - 64;
    int expected_dx = frame == 3 ? 2 : -3;
    int expected_dy = frame == 3 ? -1 : 3;
    check(encoded_dx == 16 * expected_dx && encoded_dy == 16 * expected_dy &&
          ((rgb >> 16) & 255) == gray / 2 + 32, "motion direction/magnitude", frame, x, y);
    return true;
}

static void test_motion(pixel_stream &src, pixel_stream &dst, bool write_frames)
{
    // Eight frames let us see startup, both shifts, the still pair, and flat-image rejection
    // Results appear three frames after the reference, so save frames 3 and 5 to see the shifts
    int checked_vectors = 0;
    for (int frame = 0; frame < 8; ++frame) {
        ReferenceMap map;
        if (frame >= 3) {
            GrayFrame older_frame, newer_frame;
            for (int y = 0; y < WORK_HEIGHT; ++y) {
                for (int x = 0; x < WORK_WIDTH; ++x) {
                    older_frame[y][x] = frame_pixel(frame - 3, x * DOWNSAMPLE, y * DOWNSAMPLE);
                    newer_frame[y][x] = frame_pixel(frame - 2, x * DOWNSAMPLE, y * DOWNSAMPLE);
                }
            }
            map = match_frame_reference(older_frame, newer_frame);
        }
        std::ofstream image;
        if (write_frames && (frame == 3 || frame == 5)) {
            image.open(frame == 3 ? "motion_right_up.ppm" : "motion_left_down.ppm",
                       std::ios::binary);
            check(bool(image), "image file", frame, 0, 0);
            // P6 is binary RGB, with three bytes per pixel and channel values up to 255
            image << "P6\n" << FRAME_WIDTH << ' ' << FRAME_HEIGHT << "\n255\n";
        }
        for (int y = 0; y < FRAME_HEIGHT; ++y) {
            for (int x = 0; x < FRAME_WIDTH; ++x) {
                unsigned gray = frame_pixel(frame, x, y);
                pixel_t input = make_pixel(gray * 0x010101u, x, y, FRAME_WIDTH); // Copy gray into R, G and B
                pixel_t output = transfer(src, dst, input, MODE_FLOW, frame, x, y);
                uint32_t expected = expected_pixel(input.data.to_uint(), map, frame >= 3, x, y);
                check(output.data == expected, "reference output including border blocks", frame, x, y);
                if (check_motion(input, output, frame, x, y)) ++checked_vectors;
                if (image.is_open()) {
                    unsigned rgb = output.data.to_uint();
                    char bytes[] = {char(rgb), char(rgb >> 8), char(rgb >> 16)};
                    image.write(bytes, 3);
                }
            }
        }
        std::cout << "Frame " << frame << " passed.\n";
    }
    // Two motion frames, with one border block excluded from each side
    check(checked_vectors == 2 * (BLOCK_COLS - 2) * (BLOCK_ROWS - 2),
          "vector check coverage", 0, 0, 0);
    std::cout << "PASS: " << checked_vectors << " numerical motion vectors, startup, "
                 "stationary/uniform images, boundaries, modes, and stream metadata.\n";
}

// Place an exact translated block, optionally adding a known brightness error
static void copy_shifted_block(const GrayFrame &older_frame, GrayFrame &newer_frame,
                               int x, int y, int dx, int dy, int brightness = 0)
{
    for (int row = 0; row < BLOCK_SIZE; ++row) {
        for (int column = 0; column < BLOCK_SIZE; ++column) {
            newer_frame[y + dy + row][x + dx + column] = older_frame[y + row][x + column] + brightness;
        }
    }
}

static void test_reference_cases(pixel_stream &src, pixel_stream &dst)
{
    GrayFrame older_frame, newer_frame;
    for (int y = 0; y < WORK_HEIGHT; ++y) {
        for (int x = 0; x < WORK_WIDTH; ++x) {
            older_frame[y][x] = texture(x, y);
            newer_frame[y][x] = 240; // A bright background keeps the planted matches distinct
        }
    }

    // Space blocks 24 pixels apart so their 14-wide search windows cannot overlap
    // All 49 shifts, including a confident stationary match, fit into one pair of frames
    for (int dy = -SEARCH_RADIUS; dy <= SEARCH_RADIUS; ++dy) {
        for (int dx = -SEARCH_RADIUS; dx <= SEARCH_RADIUS; ++dx) {
            int x = 16 + 24 * (dx + SEARCH_RADIUS);
            int y = 8 + 24 * (dy + SEARCH_RADIUS);
            copy_shifted_block(older_frame, newer_frame, x, y, dx, dy);
            ReferenceMatch match = match_block_reference(older_frame, newer_frame, x, y);
            check(match.dx == dx && match.dy == dy && match.best_sad == 0 && match.confident &&
                  match.show_motion == (dx != 0 || dy != 0), "reference displacement case", -2, x, y);
        }
    }

    // At the four corners, outward candidates must be skipped
    // The bottom blocks can still move down three pixels into the four spare working-image rows
    for (int y : {0, (BLOCK_ROWS - 1) * BLOCK_SIZE}) {
        for (int x : {0, (BLOCK_COLS - 1) * BLOCK_SIZE}) {
            int dx = x == 0 ? SEARCH_RADIUS : -SEARCH_RADIUS;
            copy_shifted_block(older_frame, newer_frame, x, y, dx, SEARCH_RADIUS);
            ReferenceMatch match = match_block_reference(older_frame, newer_frame, x, y);
            check(match.dx == dx && match.dy == SEARCH_RADIUS && match.show_motion,
                  "reference corner case", -2, x, y);
        }
    }

    // Seven independent cases use the right-hand strip, outside the displacement grid
    const int case_x = 208;
    for (int contrast : {15, 16}) {
        int y = contrast == 15 ? 8 : 32;
        for (int row = 0; row < BLOCK_SIZE; ++row) {
            for (int column = 0; column < BLOCK_SIZE; ++column) {
                older_frame[y + row][case_x + column] = 64 + contrast * (texture(column, row) & 1);
            }
        }
        copy_shifted_block(older_frame, newer_frame, case_x, y, 1, 0);
        ReferenceMatch match = match_block_reference(older_frame, newer_frame, case_x, y);
        check(match.best_sad == 0 && match.show_motion == (contrast == 16),
              "contrast threshold", -2, case_x, y);
    }

    // A checkerboard has texture but several equally good matches
    const int repeated_y = 56;
    for (int row = -SEARCH_RADIUS; row < BLOCK_SIZE + SEARCH_RADIUS; ++row) {
        for (int column = -SEARCH_RADIUS; column < BLOCK_SIZE + SEARCH_RADIUS; ++column) {
            newer_frame[repeated_y + row][case_x + column] = ((row + column + 2 * SEARCH_RADIUS) % 2) ? 200 : 32;
            if (row >= 0 && row < BLOCK_SIZE && column >= 0 && column < BLOCK_SIZE) {
                older_frame[repeated_y + row][case_x + column] = newer_frame[repeated_y + row][case_x + column];
            }
        }
    }
    ReferenceMatch repeated = match_block_reference(older_frame, newer_frame, case_x, repeated_y);
    check(repeated.dx == -SEARCH_RADIUS && repeated.dy == -SEARCH_RADIUS &&
          repeated.best_sad == 0 && repeated.second_sad == 0 && !repeated.confident,
          "equal-score tie order", -2, case_x, repeated_y);

    // A horizontal ramp changes by one per pixel, so a one-pixel error scores exactly 64
    // A steeper vertical ramp prevents equally good matches in neighbouring rows
    for (int gap : {63, 64}) {
        int y = gap == 63 ? 104 : 80;
        for (int row = -SEARCH_RADIUS; row < BLOCK_SIZE + SEARCH_RADIUS; ++row) {
            for (int column = -SEARCH_RADIUS; column < BLOCK_SIZE + SEARCH_RADIUS; ++column) {
                newer_frame[y + row][case_x + column] = 70 + column - 1 + 16 * row;
                if (row >= 0 && row < BLOCK_SIZE && column >= 0 && column < BLOCK_SIZE) {
                    older_frame[y + row][case_x + column] = 70 + column + 16 * row;
                }
            }
        }
        if (gap == 63) ++newer_frame[y][case_x]; // Improve only the runner-up by one
        ReferenceMatch match = match_block_reference(older_frame, newer_frame, case_x, y);
        check(match.dx == 1 && match.dy == 0 && match.best_sad == 0 && match.second_sad == gap &&
              match.show_motion == (gap == 64), "score-gap threshold", -2, case_x, y);
    }

    for (int error : {24, 25}) {
        int y = error == 24 ? 128 : 152;
        for (int row = 0; row < BLOCK_SIZE; ++row) {
            for (int column = 0; column < BLOCK_SIZE; ++column) {
                older_frame[y + row][case_x + column] = 24 + texture(column, row) % 128;
            }
        }
        copy_shifted_block(older_frame, newer_frame, case_x, y, 1, 0, error);
        ReferenceMatch match = match_block_reference(older_frame, newer_frame, case_x, y);
        check(match.best_sad == BLOCK_SIZE * BLOCK_SIZE * error && match.show_motion == (error == 24),
              "mean-error threshold", -2, case_x, y);
    }

    ReferenceMap map = match_frame_reference(older_frame, newer_frame);
    transfer(src, dst, make_pixel(0, 0, 0, FRAME_WIDTH), MODE_RESET, -2, 0, 0);
    // Frame 3 displays motion from frames 0 to 1, and frame 8 displays motion from frames 5 to 6
    // Reset on frame 4 must discard both the old map and the captured history
    for (int frame = 0; frame < 9; ++frame) {
        uint32_t mode = frame == 4 ? MODE_RESET : MODE_FLOW;
        if (frame == 8) mode |= MODE_INVERT; // Inversion happens after the motion tint
        bool show_map = frame == 3 || frame == 8;
        for (int y = 0; y < FRAME_HEIGHT; ++y) {
            for (int x = 0; x < FRAME_WIDTH; ++x) {
                uint32_t rgb = ((3 * x) & 255) | (((5 * y) & 255) << 8) | (((7 * (x + y)) & 255) << 16);
                bool older_input = frame == 0 || frame == 5;
                bool newer_input = frame == 1 || frame == 6;
                if ((older_input || newer_input) && x % DOWNSAMPLE == 0 && y % DOWNSAMPLE == 0) {
                    int gray = (older_input ? older_frame : newer_frame)[y / DOWNSAMPLE][x / DOWNSAMPLE];
                    // Different RGB channels with exactly this grayscale value
                    // 77*1 + 150*2 - 29*13 = 0, so the weighted result is still gray
                    rgb = uint32_t(gray + 1) | (uint32_t(gray + 2) << 8) | (uint32_t(gray - 13) << 16);
                }
                pixel_t input = make_pixel(rgb, x, y, FRAME_WIDTH);
                pixel_t output = transfer(src, dst, input, mode, frame, x, y);
                uint32_t expected = expected_pixel(input.data.to_uint(), map, show_map, x, y);
                if (mode & MODE_INVERT) expected ^= 0x00FFFFFFu;
                check(output.data == expected, "reference cases and reset recovery", frame, x, y);
            }
        }
        std::cout << "Reference frame " << frame << " passed.\n";
    }
    std::cout << "PASS: all 49 shifts, corners, ties, confidence thresholds, RGB sampling, and reset recovery.\n";
}

int main(int argc, char **argv)
{
    const bool write_frames = argc == 2 && std::string(argv[1]) == "--write-frames";
    const bool interfaces_only = argc == 2 && std::string(argv[1]) == "--interfaces-only";
    pixel_stream src, dst;
    test_modes(src, dst, interfaces_only);
    if (interfaces_only) {
        // Vitis preloads a transaction per pixel, so keep its RTL test short
        std::cout << "PASS: fixed-register RGB inversion and stream metadata.\n";
    } else {
        test_motion(src, dst, write_frames);
        test_reference_cases(src, dst);
    }
    return 0;
}

#include "block_matching.h"
#include <algorithm>
#include <array>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <string>

// C simulation runs the algorithm directly as C++ on your computer
// C/RTL co-simulation runs the hardware generated from that C++ in a simulator
// This file supports both, --interfaces-only selects a short check for co-simulation

// Use ordinary arrays and integers to calculate the results we expect from the hardware
using GrayFrame = std::array<std::array<uint8_t, WORK_WIDTH>, WORK_HEIGHT>;

struct ReferenceMatch {
    int dx = 0, dy = 0;
    int best_sad = std::numeric_limits<int>::max();
    int second_sad = std::numeric_limits<int>::max();
    bool confident = false;
};

struct ReferenceSettings {
    int min_contrast = DEFAULT_MIN_CONTRAST;
    int min_sad_gap = DEFAULT_MIN_SAD_GAP;
    int max_mean_sad = DEFAULT_MAX_MEAN_SAD;
    int radius = SEARCH_RADIUS;
};

// Pack the software fields here, independently of the hardware's unpacking code
static uint32_t pack_settings(const ReferenceSettings &settings)
{
    return uint32_t(settings.min_contrast) | (uint32_t(settings.min_sad_gap) << 8) |
           (uint32_t(settings.max_mean_sad) << 22) | (uint32_t(settings.radius) << 30);
}

// This is the simplest version of the algorithm, use it as a guide to the hardware code
// Take the block starting at (origin_x, origin_y) in the older image and find it in the newer one
// Try nearby positions, add up the pixel differences, and keep the shift with the lowest total
// Positive dx means right and positive dy means down, measured in the smaller grayscale image
static ReferenceMatch match_block_reference(const GrayFrame &older_frame, const GrayFrame &newer_frame,
                                            int origin_x, int origin_y,
                                            const ReferenceSettings &settings = {})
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

    // Try rows of candidate positions from top to bottom, going left to right within each row
    // If two candidates have the same score, keep the first one
    for (int dy = -settings.radius; dy <= settings.radius; ++dy) {
        for (int dx = -settings.radius; dx <= settings.radius; ++dx) {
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
                // If another shift is just as good as the winner, confidence should be false
                match.second_sad = sad;
            }
        }
    }

    bool enough_contrast = brightest - darkest >= settings.min_contrast;
    bool has_runner_up = match.second_sad != std::numeric_limits<int>::max();
    // Radius zero has no alternative match, so only a disabled gap check can pass
    bool distinct_match = settings.min_sad_gap == 0 ||
                          (has_runner_up && match.second_sad - match.best_sad >= settings.min_sad_gap);
    bool close_match = match.best_sad <= BLOCK_SIZE * BLOCK_SIZE * settings.max_mean_sad;
    match.confident = enough_contrast && distinct_match && close_match;
    return match;
}

using ReferenceMap = std::array<ReferenceMatch, BLOCK_COUNT>;

static ReferenceMap match_frame_reference(const GrayFrame &older_frame, const GrayFrame &newer_frame,
                                         const ReferenceSettings &settings = {})
{
    ReferenceMap map;
    for (int block_y = 0; block_y < BLOCK_ROWS; ++block_y) {
        for (int block_x = 0; block_x < BLOCK_COLS; ++block_x) {
            map[block_y * BLOCK_COLS + block_x] = match_block_reference(
                older_frame, newer_frame, block_x * BLOCK_SIZE, block_y * BLOCK_SIZE, settings);
        }
    }
    return map;
}

static void check(bool passed, const char *what, int frame, int x, int y)
{
    if (!passed) {
        std::cerr << "FAIL: " << what << " at frame " << frame
                  << ", pixel (" << x << ", " << y << ")\n";
        std::exit(1);
    }
}

// Make a noisy pattern with enough detail to recognise when it moves
// Mix x and y using fixed numbers so the same position always gets the same brightness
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

// Keep the input queue, output queue and saved results together for each test
struct TestIO {
    pixel_stream src, dst;
    std::array<uint32_t, SNAPSHOT_WORDS> snapshot = {};
    uint32_t completed_id = 0;
    uint32_t next_frame_id = 0;
};

static void transfer(TestIO &io, pixel_t input, uint32_t control, uint32_t request_id, int x, int y,
                     uint32_t config_word = 0)
{
    if (input.user) ++io.next_frame_id;
    io.src.write(input);
    block_matching(io.src, io.dst, control, request_id, io.completed_id, io.snapshot.data(), config_word);
    check(!io.dst.empty(), "missing output", io.next_frame_id - 1, x, y);
    pixel_t output = io.dst.read();
    check(io.src.empty() && io.dst.empty(), "stream count", io.next_frame_id - 1, x, y);
    check(output.data == input.data && output.user == input.user && output.last == input.last &&
          output.keep == input.keep && output.strb == input.strb &&
          output.id == input.id && output.dest == input.dest,
          "unchanged video and markers", io.next_frame_id - 1, x, y);
}

static uint32_t video_pixel(const GrayFrame &frame, int x, int y)
{
    // Give skipped pixels a different pattern so the test catches sampling the wrong positions
    uint32_t rgb = ((3 * x) & 255) | (((5 * y) & 255) << 8) | (((7 * (x + y)) & 255) << 16);
    if (x % DOWNSAMPLE == 0 && y % DOWNSAMPLE == 0) {
        int gray = frame[y / DOWNSAMPLE][x / DOWNSAMPLE];
        if (gray >= 13 && gray <= 253) {
            // Make R, G and B different while keeping the expected grayscale value
            // The brightness changes cancel because 77*1 + 150*2 - 29*13 = 0
            rgb = uint32_t(gray + 1) | (uint32_t(gray + 2) << 8) | (uint32_t(gray - 13) << 16);
        } else {
            rgb = uint32_t(gray) * 0x010101u;
        }
    }
    return rgb;
}

// Send pixels one at a time, optionally stopping partway through to change a control
// Once results are ready, read one saved word per pixel to imitate Python reading slowly
// Check that the saved results stay unchanged while more video arrives
static int feed_video(TestIO &io, const GrayFrame &frame, uint32_t control, uint32_t request_id,
                      int begin = 0, int end = FRAME_WIDTH * FRAME_HEIGHT, uint32_t config_word = 0)
{
    bool holding = request_id != 0 && io.completed_id == request_id;
    auto frozen = io.snapshot;
    int first_ready = -1;
    for (int index = begin; index < end; ++index) {
        int x = index % FRAME_WIDTH;
        int y = index / FRAME_WIDTH;
        transfer(io, make_pixel(video_pixel(frame, x, y), x, y, FRAME_WIDTH),
                 control, request_id, x, y, config_word);
        if (request_id != 0 && io.completed_id == request_id && !holding) {
            first_ready = index;
            frozen = io.snapshot;
            holding = true;
        }
        if (holding) {
            check(io.completed_id == request_id && io.snapshot[index % SNAPSHOT_WORDS] == frozen[index % SNAPSHOT_WORDS],
                  "snapshot changed during a slow read", io.next_frame_id - 1, x, y);
        }
    }
    if (holding) check(io.snapshot == frozen, "snapshot changed after publication", io.next_frame_id - 1, 0, 0);
    return first_ready;
}

// Restore a signed value from its stored byte, for example 255 means -1
static int signed_byte(uint32_t value)
{
    int byte = value & 255;
    return byte < 128 ? byte : byte - 256;
}

static void check_snapshot(const TestIO &io, const ReferenceMap &expected,
                           uint32_t request_id, uint32_t older_id, uint32_t newer_id)
{
    check(io.completed_id == request_id, "completion ID", newer_id, 0, 0);
    check(io.snapshot[0] == older_id && io.snapshot[1] == newer_id, "frame pair IDs", newer_id, 0, 0);
    for (int index = 0; index < BLOCK_COUNT; ++index) {
        uint32_t word = io.snapshot[SNAPSHOT_HEADER_WORDS + index];
        const ReferenceMatch &match = expected[index];
        // Decode the stored bytes here instead of reusing the hardware code, so packing mistakes get caught
        check(signed_byte(word) == match.dx && signed_byte(word >> 8) == match.dy &&
              bool((word >> 16) & 1) == match.confident && (word >> 17) == 0,
              "reference vector, confidence, order or spare bits", newer_id, index % BLOCK_COLS, index / BLOCK_COLS);
    }
}

static GrayFrame shifted_frame(int dx, int dy)
{
    GrayFrame frame;
    for (int y = 0; y < WORK_HEIGHT; ++y) {
        for (int x = 0; x < WORK_WIDTH; ++x) frame[y][x] = texture(x - dx, y - dy);
    }
    return frame;
}

static void reset_history(TestIO &io)
{
    transfer(io, make_pixel(0, 0, 0, FRAME_WIDTH), CONTROL_RESET, 0, 0, 0);
    check(io.completed_id == 0, "reset invalidates the snapshot", io.next_frame_id - 1, 0, 0);
}

static void test_motion(TestIO &io)
{
    // Test movement, no movement, and images with no detail to match
    std::array<GrayFrame, 8> frames;
    frames[0] = shifted_frame(0, 0);
    frames[1] = shifted_frame(2, -1);
    frames[2] = frames[1];
    frames[3] = shifted_frame(-1, 2);
    for (int frame = 4; frame < 8; ++frame) {
        for (auto &row : frames[frame]) row.fill(96);
    }
    uint32_t first_id = io.next_frame_id;
    int known_vectors = 0;
    for (int frame = 0; frame < 8; ++frame) {
        // Any fresh nonzero ID works, 100 simply keeps these requests easy to recognise
        uint32_t request = 100 + frame;
        int ready_at = feed_video(io, frames[frame], CONTROL_RUN, request);
        if (frame < 2) {
            check(io.completed_id == 0, "warm-up must not publish", frame, 0, 0);
        } else {
            ReferenceMap expected = match_frame_reference(frames[frame - 2], frames[frame - 1]);
            check_snapshot(io, expected, request, first_id + frame - 2, first_id + frame - 1);
            check(ready_at > 0 && ready_at < FRAME_WIDTH * FRAME_HEIGHT - 1,
                  "map must be ready during the matching frame", frame, 0, 0);
            if (frame == 2 || frame == 4) {
                for (int y = 1; y < BLOCK_ROWS - 1; ++y) {
                    for (int x = 1; x < BLOCK_COLS - 1; ++x) {
                        uint32_t word = io.snapshot[SNAPSHOT_HEADER_WORDS + y * BLOCK_COLS + x];
                        check(signed_byte(word) == (frame == 2 ? 2 : -3) &&
                              signed_byte(word >> 8) == (frame == 2 ? -1 : 3) && (word & (1u << 16)),
                              "known displacement", frame, x, y);
                        ++known_vectors;
                    }
                }
            }
        }
        std::cout << "Motion frame " << frame << " passed\n";
    }
    // Two moving pairs, each with 38 interior columns and 20 interior rows, give 1520 checks
    check(known_vectors == 1520, "known-vector coverage", 0, 0, 0);
}

// Copy a block to a shifted position, optionally making every pixel a little brighter
static void copy_shifted_block(const GrayFrame &older_frame, GrayFrame &newer_frame,
                               int x, int y, int dx, int dy, int brightness = 0)
{
    for (int row = 0; row < BLOCK_SIZE; ++row) {
        for (int column = 0; column < BLOCK_SIZE; ++column) {
            newer_frame[y + dy + row][x + dx + column] = older_frame[y + row][x + column] + brightness;
        }
    }
}

static void make_reference_frames(GrayFrame &older_frame, GrayFrame &newer_frame)
{
    for (int y = 0; y < WORK_HEIGHT; ++y) {
        for (int x = 0; x < WORK_WIDTH; ++x) {
            older_frame[y][x] = texture(x, y);
            newer_frame[y][x] = 240; // Bright background makes the copied blocks easier to identify
        }
    }

    // Make one example for each of the 49 possible shifts, including no movement
    // Space them 24 pixels apart so each search sees only its own example
    for (int dy = -SEARCH_RADIUS; dy <= SEARCH_RADIUS; ++dy) {
        for (int dx = -SEARCH_RADIUS; dx <= SEARCH_RADIUS; ++dx) {
            int x = 16 + 24 * (dx + SEARCH_RADIUS);
            int y = 8 + 24 * (dy + SEARCH_RADIUS);
            copy_shifted_block(older_frame, newer_frame, x, y, dx, dy);
            ReferenceMatch match = match_block_reference(older_frame, newer_frame, x, y);
            check(match.dx == dx && match.dy == dy && match.best_sad == 0 &&
                  match.confident, "reference displacement case", -2, x, y);
        }
    }

    // At image corners, ignore shifts that would put part of a candidate outside the image
    // The last block row has four grayscale rows below it, so downward shifts still fit there
    for (int y : {0, (BLOCK_ROWS - 1) * BLOCK_SIZE}) {
        for (int x : {0, (BLOCK_COLS - 1) * BLOCK_SIZE}) {
            int dx = x == 0 ? SEARCH_RADIUS : -SEARCH_RADIUS;
            copy_shifted_block(older_frame, newer_frame, x, y, dx, SEARCH_RADIUS);
            ReferenceMatch match = match_block_reference(older_frame, newer_frame, x, y);
            check(match.dx == dx && match.dy == SEARCH_RADIUS && match.confident,
                  "reference corner case", -2, x, y);
        }
    }

    // Put seven confidence tests on the right, away from the shift examples above
    // Their coordinates just keep the test patterns from overlapping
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
        check(match.best_sad == 0 && match.confident == (contrast == 16),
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

    // Increase brightness by 1 for each step to the right, so a one-pixel error adds 64 to SAD
    // Increase it by 16 for each step down, so shifting to another row gives a worse match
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
        // Lower the second-best score from 64 to 63 to test just below the confidence threshold
        if (gap == 63) ++newer_frame[y][case_x];
        ReferenceMatch match = match_block_reference(older_frame, newer_frame, case_x, y);
        check(match.dx == 1 && match.dy == 0 && match.best_sad == 0 && match.second_sad == gap &&
              match.confident == (gap == 64), "score-gap threshold", -2, case_x, y);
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
        check(match.best_sad == BLOCK_SIZE * BLOCK_SIZE * error && match.confident == (error == 24),
              "mean-error threshold", -2, case_x, y);
    }
}

static void test_reference_cases(TestIO &io, const GrayFrame &older_frame, const GrayFrame &newer_frame)
{
    reset_history(io);
    uint32_t first_id = io.next_frame_id;
    ReferenceMap expected = match_frame_reference(older_frame, newer_frame);
    feed_video(io, older_frame, CONTROL_RUN, 200);
    feed_video(io, newer_frame, CONTROL_RUN, 200);
    int ready_at = feed_video(io, older_frame, CONTROL_RUN, 200);
    check(ready_at > 0, "reference map was not published", first_id + 2, 0, 0);
    check_snapshot(io, expected, 200, first_id, first_id + 1);

    // Keep the same request ID and check that later video cannot overwrite the saved result
    auto frozen = io.snapshot;
    feed_video(io, newer_frame, CONTROL_RUN, 200);
    feed_video(io, newer_frame, CONTROL_RUN, 200);
    check(io.snapshot == frozen, "absent reader must not lose the map", io.next_frame_id - 1, 0, 0);
    std::cout << "PASS: all 49 shifts, corners, ties, thresholds, stationary confidence and RGB sampling\n";
}

static void test_runtime_settings(TestIO &io, const GrayFrame &older_frame, const GrayFrame &newer_frame)
{
    // Reuse the threshold examples at x=208 and move each threshold across its known score
    check(match_block_reference(older_frame, newer_frame, 208, 8, {15, 64, 24, 3}).confident,
          "lower contrast threshold should accept contrast 15", -2, 208, 8);
    check(!match_block_reference(older_frame, newer_frame, 208, 32, {17, 64, 24, 3}).confident,
          "higher contrast threshold should reject contrast 16", -2, 208, 32);
    check(match_block_reference(older_frame, newer_frame, 208, 104, {16, 63, 24, 3}).confident,
          "lower gap threshold should accept gap 63", -2, 208, 104);
    check(!match_block_reference(older_frame, newer_frame, 208, 80, {16, 65, 24, 3}).confident,
          "higher gap threshold should reject gap 64", -2, 208, 80);
    check(!match_block_reference(older_frame, newer_frame, 208, 128, {16, 64, 23, 3}).confident,
          "lower error limit should reject mean error 24", -2, 208, 128);
    check(match_block_reference(older_frame, newer_frame, 208, 152, {16, 64, 25, 3}).confident,
          "higher error limit should accept mean error 25", -2, 208, 152);

    struct SettingsCase {
        const char *name;
        ReferenceSettings settings;
        bool custom;
    };
    // Settings are contrast, SAD gap, mean SAD, radius, in that order
    // Alternate the frame direction so every incoming frame can test a different configuration
    // Keep the threshold cases on even entries, where the reference examples move forwards
    const SettingsCase cases[] = {
        {"legacy defaults ignore the configuration register", {255, 16383, 255, 3}, false},
        {"radius 2", {16, 64, 24, 2}, true},
        {"explicit defaults", {}, true},
        {"radius 1", {16, 64, 24, 1}, true},
        {"contrast 15", {15, 64, 24, 3}, true},
        {"radius 0 with uniqueness required", {16, 64, 24, 0}, true},
        {"contrast 17", {17, 64, 24, 3}, true},
        {"radius 0 with uniqueness disabled", {16, 0, 24, 0}, true},
        {"SAD gap 63", {16, 63, 24, 3}, true},
        {"all fields zero", {0, 0, 0, 0}, true},
        {"SAD gap 65", {16, 65, 24, 3}, true},
        {"all fields at their maximum", {255, 16383, 255, 3}, true},
        {"mean SAD 23", {16, 64, 23, 3}, true},
        {"all quality checks relaxed", {0, 0, 255, 3}, true},
        {"mean SAD 25", {16, 64, 25, 3}, true},
        {"maximum SAD gap", {0, 16383, 255, 3}, true},
        {"maximum contrast", {255, 0, 255, 3}, true},
    };
    check(pack_settings({}) == DEFAULT_CONFIG_WORD, "default configuration encoding", -2, 0, 0);
    check(pack_settings({255, 16383, 255, 3}) == 0xFFFFFFFFu, "maximum configuration encoding", -2, 0, 0);

    reset_history(io);
    feed_video(io, older_frame, CONTROL_RUN, 0);
    feed_video(io, newer_frame, CONTROL_RUN, 0);
    std::array<uint32_t, BLOCK_COUNT> legacy_vectors;
    int default_ready_at = -1;
    int case_index = 0;
    const int frame_pixels = FRAME_WIDTH * FRAME_HEIGHT;
    for (const SettingsCase &test : cases) {
        const GrayFrame &pair_older = case_index % 2 == 0 ? older_frame : newer_frame;
        const GrayFrame &pair_newer = case_index % 2 == 0 ? newer_frame : older_frame;
        ReferenceSettings expected_settings = test.custom ? test.settings : ReferenceSettings{};
        ReferenceMap expected = match_frame_reference(pair_older, pair_newer, expected_settings);
        uint32_t word = pack_settings(test.settings);
        uint32_t control = CONTROL_RUN | (test.custom ? CONTROL_CUSTOM_CONFIG : 0u);
        uint32_t request = 300 + case_index;
        uint32_t older_id = io.next_frame_id - 2;
        int ready_at = feed_video(io, pair_older, control, request, 0, frame_pixels, word);
        check_snapshot(io, expected, request, older_id, older_id + 1);

        if (case_index == 0) {
            default_ready_at = ready_at;
            std::copy(io.snapshot.begin() + SNAPSHOT_HEADER_WORDS, io.snapshot.end(), legacy_vectors.begin());
        } else if (case_index == 2) {
            check(std::equal(legacy_vectors.begin(), legacy_vectors.end(), io.snapshot.begin() + SNAPSHOT_HEADER_WORDS),
                  "explicit defaults must preserve every vector bit", older_id, 0, 0);
        }
        check(ready_at > 0 && ready_at == default_ready_at,
              "runtime settings must preserve the matching schedule", older_id, 0, 0);

        std::cout << "Runtime settings passed: " << test.name << '\n';
        ++case_index;
    }
}

static void test_settings_boundaries(TestIO &io, const GrayFrame &older_frame, const GrayFrame &newer_frame)
{
    const int change_at = 20000; // Some vectors have been saved, but most are still being calculated
    const int frame_pixels = FRAME_WIDTH * FRAME_HEIGHT;
    const uint32_t custom = CONTROL_RUN | CONTROL_CUSTOM_CONFIG;
    // With radius zero and every quality check disabled, all vectors are confidently stationary
    const ReferenceSettings stationary_settings = {0, 0, 255, 0};
    const uint32_t stationary_word = pack_settings(stationary_settings);
    const ReferenceMap default_map = match_frame_reference(older_frame, newer_frame);
    const ReferenceMap stationary_map = match_frame_reference(newer_frame, older_frame, stationary_settings);
    for (const ReferenceMatch &match : stationary_map) {
        check(match.dx == 0 && match.dy == 0 && match.confident,
              "radius-zero fixture", -2, 0, 0);
    }

    reset_history(io);
    feed_video(io, older_frame, CONTROL_RUN, 0);
    feed_video(io, newer_frame, CONTROL_RUN, 0);

    // Write a completely different settings word after the first part of the map is saved
    // Every vector must still use the defaults latched at this frame's first pixel
    uint32_t matching_id = io.next_frame_id;
    feed_video(io, older_frame, custom, 400, 0, change_at, DEFAULT_CONFIG_WORD);
    check(io.completed_id == 0, "settings change must happen before publication", matching_id, 0, 0);
    feed_video(io, older_frame, custom, 400, change_at, frame_pixels, stationary_word);
    check_snapshot(io, default_map, 400, matching_id - 2, matching_id - 1);

    // The following frame uses the new settings immediately, keeping the existing frame history
    matching_id = io.next_frame_id;
    feed_video(io, newer_frame, custom, 401, 0, frame_pixels, stationary_word);
    check_snapshot(io, stationary_map, 401, matching_id - 2, matching_id - 1);

    // The custom-settings enable bit is also held for a whole frame
    matching_id = io.next_frame_id;
    feed_video(io, older_frame, CONTROL_RUN, 402, 0, change_at, stationary_word);
    feed_video(io, older_frame, custom, 402, change_at, frame_pixels, stationary_word);
    check_snapshot(io, default_map, 402, matching_id - 2, matching_id - 1);
    matching_id = io.next_frame_id;
    feed_video(io, newer_frame, custom, 403, 0, frame_pixels, stationary_word);
    check_snapshot(io, stationary_map, 403, matching_id - 2, matching_id - 1);

    auto frozen = io.snapshot;
    feed_video(io, older_frame, custom, 403, 0, frame_pixels, DEFAULT_CONFIG_WORD);
    feed_video(io, newer_frame, CONTROL_RUN, 403, 0, frame_pixels, 0xFFFFFFFFu);
    check(io.completed_id == 403 && io.snapshot == frozen,
          "settings changes must preserve a completed snapshot", io.next_frame_id - 1, 0, 0);
    std::cout << "PASS: frame-boundary settings, continuous history and frozen results\n";
}

static void test_requests_and_recovery(TestIO &io, const GrayFrame &frame)
{
    // Interrupt after some vectors have been saved, well before the whole map is ready
    const int change_at = 20000;
    ReferenceMap stationary = match_frame_reference(frame, frame);

    // Start request 201, then write request 0 partway through the frame to cancel it
    feed_video(io, frame, CONTROL_RUN, 201, 0, change_at);
    check(io.completed_id == 0, "partial map was published", io.next_frame_id - 1, 0, 0);
    auto cancelled = io.snapshot;
    feed_video(io, frame, CONTROL_RUN, 0, change_at);
    check(io.completed_id == 0 && io.snapshot == cancelled, "cancellation", io.next_frame_id - 1, 0, 0);

    // Change the request ID while work is in progress
    // The old request must stop, and the new one must wait for the next frame
    feed_video(io, frame, CONTROL_RUN, 202, 0, change_at);
    feed_video(io, frame, CONTROL_RUN, 203, change_at);
    check(io.completed_id == 0, "replacement must wait for SOF", io.next_frame_id - 1, 0, 0);
    uint32_t matching_id = io.next_frame_id;
    feed_video(io, frame, CONTROL_RUN, 203);
    check_snapshot(io, stationary, 203, matching_id - 2, matching_id - 1);

    // Disable matching partway through a frame
    // The current frame should finish, and matching should stop when the next frame starts
    feed_video(io, frame, CONTROL_RUN, 204, 0, change_at);
    feed_video(io, frame, 0, 204, change_at);
    check_snapshot(io, stationary, 204, io.next_frame_id - 3, io.next_frame_id - 2);
    auto frozen = io.snapshot;
    feed_video(io, frame, 0, 205);
    check(io.completed_id == 0 && io.snapshot == frozen, "disabled capture", io.next_frame_id - 1, 0, 0);

    uint32_t first_id = io.next_frame_id;
    feed_video(io, frame, CONTROL_RUN, 205);
    feed_video(io, frame, CONTROL_RUN, 205);
    check(io.completed_id == 0, "history after disable", io.next_frame_id - 1, 0, 0);
    feed_video(io, frame, CONTROL_RUN, 205);
    check_snapshot(io, stationary, 205, first_id, first_id + 1);

    // Reset while results are unfinished, then check that two new frames are needed before matching
    feed_video(io, frame, CONTROL_RUN, 206, 0, change_at);
    reset_history(io);
    first_id = io.next_frame_id;
    feed_video(io, frame, CONTROL_RUN, 207);
    feed_video(io, frame, CONTROL_RUN, 207);
    check(io.completed_id == 0, "reset warm-up", io.next_frame_id - 1, 0, 0);
    feed_video(io, frame, CONTROL_RUN, 207);
    check_snapshot(io, stationary, 207, first_id, first_id + 1);

    // Mark the end of a line too early, this frame must be discarded and its result must not be completed
    feed_video(io, frame, CONTROL_RUN, 208, 0, change_at);
    int x = change_at % FRAME_WIDTH, y = change_at / FRAME_WIDTH;
    pixel_t bad_pixel = make_pixel(video_pixel(frame, x, y), x, y, FRAME_WIDTH);
    bad_pixel.last = true;
    transfer(io, bad_pixel, CONTROL_RUN, 208, x, y);
    feed_video(io, frame, CONTROL_RUN, 208, change_at + 1);
    check(io.completed_id == 0, "bad geometry must not publish", io.next_frame_id - 1, 0, 0);
    first_id = io.next_frame_id;
    feed_video(io, frame, CONTROL_RUN, 208);
    feed_video(io, frame, CONTROL_RUN, 208);
    check(io.completed_id == 0, "bad frame must not enter history", io.next_frame_id - 1, 0, 0);
    feed_video(io, frame, CONTROL_RUN, 208);
    check_snapshot(io, stationary, 208, first_id, first_id + 1);
    std::cout << "PASS: cancellation, replacement, SOF control, reset, malformed frames and recovery\n";
}

int main(int argc, char **argv)
{
    const std::string option = argc == 2 ? argv[1] : "";
    if (option == "--interfaces-only") {
        // Vitis writes the whole snapshot array to simulation files for every pixel we send
        // A full frame has 1280 * 720 pixels, so use only 48 here to keep those files small
        // Matching stays off, this only checks that pixels and their flags pass through unchanged
        // Run without this option to check motion vectors and requests directly in C++
        TestIO io;
        for (int i = 0; i < 48; ++i) {
            pixel_t pixel = make_pixel(0x123400u + i, i % 4, i / 4, 4);
            // Write the settings register during the second half, with matching still disabled
            bool custom = i >= 24;
            transfer(io, pixel, custom ? CONTROL_CUSTOM_CONFIG : 0u, 0, i % 4, i / 4,
                     custom ? DEFAULT_CONFIG_WORD : 0u);
        }
        check(io.completed_id == 0, "idle interface", 0, 0, 0);
        std::cout << "PASS: video forwarding and idle snapshot interface\n";
        return 0;
    }

    GrayFrame older_frame, newer_frame;
    make_reference_frames(older_frame, newer_frame);
    check(option.empty(), "unknown testbench option", 0, 0, 0);
    TestIO io;
    test_motion(io);
    test_reference_cases(io, older_frame, newer_frame);
    test_requests_and_recovery(io, newer_frame);
    test_runtime_settings(io, older_frame, newer_frame);
    test_settings_boundaries(io, older_frame, newer_frame);
    std::cout << "PASS: direct reference vectors, coherent snapshots and unchanged video\n";
    return 0;
}

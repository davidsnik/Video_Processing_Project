#pragma once // Include this header only once in each C++ source file

#include <cstdint>
#include <ap_axi_sdata.h>
#include <hls_stream.h>

// A pixel packet contains the colour bytes and flags that describe its place in the video
// data[7:0] holds red, [15:8] green, [23:16] blue, and [31:24] the extra RGBA byte
// user is 1 on the first pixel of a frame, last is 1 on the last pixel of each line
// In ap_axiu<32, 1, 1, 1>, 32 is the data width and the 1s are the user, id and dest widths
using pixel_t = ap_axiu<32, 1, 1, 1>;
// A stream is a queue of these packets, read() takes the next one and write() adds one
using pixel_stream = hls::stream<pixel_t>;

// These are the dimensions of the course's 720p video stream
constexpr int FRAME_WIDTH = 1280;
constexpr int FRAME_HEIGHT = 720;

// Keep every fourth pixel and row so we only match a 320 x 180 grayscale image
constexpr int DOWNSAMPLE = 4;
constexpr int WORK_WIDTH = FRAME_WIDTH / DOWNSAMPLE;
constexpr int WORK_HEIGHT = FRAME_HEIGHT / DOWNSAMPLE;
constexpr int BLOCK_SIZE = 8; // Compare 8 x 8 pixels at a time in the smaller image
constexpr int SEARCH_RADIUS = 3; // Hardware maximum, software can select a smaller radius
constexpr int SEARCH_SIZE = BLOCK_SIZE + 2 * SEARCH_RADIUS; // 8 + 3 on each side gives a 14 x 14 window
constexpr int BLOCK_COLS = WORK_WIDTH / BLOCK_SIZE; // 40 complete blocks across
constexpr int BLOCK_ROWS = WORK_HEIGHT / BLOCK_SIZE; // 22 block rows, leaving 4 grayscale rows without their own vectors
constexpr int VIDEO_BLOCK_SIZE = BLOCK_SIZE * DOWNSAMPLE; // One vector describes a 32 x 32 region of the original video
constexpr int BLOCK_COUNT = BLOCK_COLS * BLOCK_ROWS; // 40 * 22 = 880 motion vectors

// The implementation uses counters and calculation stages built for these sizes
// Stop compilation if they change, because changing the constants alone is not enough
static_assert(BLOCK_SIZE == 8 && SEARCH_RADIUS == 3, "Update the SAD pipeline for a different block/search size");
static_assert(FRAME_WIDTH == 1280 && FRAME_HEIGHT == 720 && DOWNSAMPLE == 4,
              "Recheck buffering, counters and the per-frame search budget when changing geometry");

// SAD means sum of absolute differences, the total pixel error between two blocks
// These defaults decide whether the best match is reliable enough to trust
constexpr int DEFAULT_MIN_CONTRAST = 16; // Brightest minus darkest pixel must differ by at least 16
constexpr int DEFAULT_MIN_SAD_GAP = 64; // Best score must beat second best by 64, averaging 1 per block pixel
constexpr int DEFAULT_MAX_MEAN_SAD = 24; // Allow an average pixel difference of at most 24 out of 255

// Pack all settings into one register so a software write changes them together
// Bits 7:0 are minimum contrast, 21:8 minimum SAD gap, 29:22 maximum mean SAD, 31:30 radius
// Their ranges are 0 to 255, 0 to 16383, 0 to 255 and 0 to 3 respectively
// A zero SAD gap disables the uniqueness check, including when radius is zero
constexpr uint32_t DEFAULT_CONFIG_WORD = uint32_t(DEFAULT_MIN_CONTRAST) |
    (uint32_t(DEFAULT_MIN_SAD_GAP) << 8) | (uint32_t(DEFAULT_MAX_MEAN_SAD) << 22) |
    (uint32_t(SEARCH_RADIUS) << 30);

// Enable and reset changes take effect when the next frame starts
// Cancelling a request takes effect on the next incoming pixel
constexpr uint32_t CONTROL_RUN = 1; // Store incoming frames and compare them once two are ready
constexpr uint32_t CONTROL_RESET = 2; // Forget the stored frames, even if CONTROL_RUN is also set
constexpr uint32_t CONTROL_CUSTOM_CONFIG = 4; // Use config_word, otherwise keep the defaults above

// Python uses these byte offsets with matcher.read() and matcher.write()
// They must match the interface pragmas in block_matching.cpp
constexpr int CONTROL_OFFSET = 0x10;
constexpr int REQUEST_OFFSET = 0x18;
constexpr int COMPLETED_OFFSET = 0x20;
constexpr int CONFIG_OFFSET = 0x28;
constexpr int SNAPSHOT_OFFSET = 0x1000;

// A snapshot is one complete set of results saved for Python to read
// The first two 32-bit words identify the older and newer frames
// The next 880 words hold vectors, going left to right across each row, then down
// Each vector uses bits 0 to 7 for signed dx, 8 to 15 for signed dy, and bit 16 for confidence
// All other bits are zero, positive dx means right, and positive dy means down
// A shift of 1 here means 1 grayscale pixel, which is 4 pixels in the original video
constexpr int SNAPSHOT_HEADER_WORDS = 2;
constexpr int SNAPSHOT_WORDS = SNAPSHOT_HEADER_WORDS + BLOCK_COUNT;
constexpr int CONFIDENT_BIT = 16;

// Python writes a new nonzero request ID and waits until completed_id has the same value
// It can then read the saved results, which stay unchanged until a new request is accepted
// A request starts at the next frame boundary with two complete earlier frames available
// Request 0 cancels a pending snapshot, and frame IDs count frame starts since FPGA reset
// Settings are sampled at frame start, write them before requesting a new snapshot
void block_matching(pixel_stream &src, pixel_stream &dst,
                    uint32_t control, uint32_t request_id, uint32_t &completed_id,
                    uint32_t snapshot[SNAPSHOT_WORDS], uint32_t config_word = 0);

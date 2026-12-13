#pragma once // Include this header only once in each C++ source file

#include <cstdint>
#include <ap_axi_sdata.h>
#include <hls_stream.h>

// One packet carries one RGBA pixel plus the stream markers
// data[7:0] is red, [15:8] is green, [23:16] is blue, [31:24] is the upper byte
// user marks the first pixel of a frame, last marks the last pixel of each line
// The three 1s below give user, id and dest one bit each
using pixel_t = ap_axiu<32, 1, 1, 1>;
using pixel_stream = hls::stream<pixel_t>;

// These are the dimensions of the course's 720p video stream
constexpr int FRAME_WIDTH = 1280;
constexpr int FRAME_HEIGHT = 720;

// Keep every fourth pixel and row so we only match a 320 x 180 grayscale image
constexpr int DOWNSAMPLE = 4;
constexpr int WORK_WIDTH = FRAME_WIDTH / DOWNSAMPLE;
constexpr int WORK_HEIGHT = FRAME_HEIGHT / DOWNSAMPLE;
constexpr int BLOCK_SIZE = 8; // Compare 8 x 8 pixels at a time in the smaller image
constexpr int SEARCH_RADIUS = 3; // Search up to three pixels in each direction, giving 7 x 7 candidates
constexpr int SEARCH_SIZE = BLOCK_SIZE + 2 * SEARCH_RADIUS; // 8 + 3 on each side gives a 14 x 14 window
constexpr int BLOCK_COLS = WORK_WIDTH / BLOCK_SIZE; // 40 complete blocks across
constexpr int BLOCK_ROWS = WORK_HEIGHT / BLOCK_SIZE; // 22 complete rows, leaving the bottom 16 video rows unchanged
constexpr int VIDEO_BLOCK_SIZE = BLOCK_SIZE * DOWNSAMPLE; // One motion vector colours a 32 x 32 region of the live video
constexpr int BLOCK_COUNT = BLOCK_COLS * BLOCK_ROWS; // 40 * 22 = 880 motion vectors

// These sizes are fixed for now because the counters and SAD adder tree depend on them
static_assert(BLOCK_SIZE == 8 && SEARCH_RADIUS == 3, "Update the SAD pipeline for a different block/search size");
static_assert(FRAME_WIDTH == 1280 && FRAME_HEIGHT == 720 && DOWNSAMPLE == 4,
              "Recheck buffering, counters and the per-frame search budget when changing geometry");

// These are tuning choices, not values calculated from the frame size
constexpr int MIN_CONTRAST = 16; // Brightest minus darkest pixel must be at least 16 out of 255
constexpr int MIN_SAD_GAP = 64; // Best score must beat second best by 64, averaging 1 per block pixel
constexpr int MAX_MEAN_SAD = 24; // Allow an average pixel difference of at most 24 out of 255

// test_mode is the CPU register at byte offset 0x10, also used by the notebook
// We sample it at the start of a frame so the mode cannot change halfway through
constexpr uint32_t MODE_BYPASS = 0; // No flags set
constexpr uint32_t MODE_INVERT = 1; // Bit 0 flips the RGB bytes
constexpr uint32_t MODE_FLOW = 2; // Bit 1 enables motion matching and colouring
constexpr uint32_t MODE_RESET = 4; // Bit 2 discards history, hold it for at least one frame
constexpr uint32_t MODE_MASK = MODE_INVERT | MODE_FLOW | MODE_RESET; // Only these three bits are used

void block_matching(pixel_stream &src, pixel_stream &dst, uint32_t test_mode);

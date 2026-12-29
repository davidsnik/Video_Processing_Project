#pragma once

#include <ap_axi_sdata.h>
#include <ap_int.h>
#include <hls_stream.h>
#include <stdint.h>

// Draws one arrow per 32 x 32 block straight into a 1280 x 720 video stream.
// Same pixel packets as block_matching.h: data[7:0] red, [15:8] green, [23:16] blue,
// user = 1 on the first pixel of a frame, last = 1 on the last pixel of a line.
using pixel_t = ap_axiu<32, 1, 1, 1>;
using pixel_stream = hls::stream<pixel_t>;

constexpr int BLOCK_PIXELS = 32;                    // one arrow covers 32 x 32 video pixels
constexpr int ARROW_COLUMNS = 40;                   // 1280 / 32
constexpr int ARROW_ROWS = 22;                      // the lowest 16 lines have no arrows
constexpr int ARROW_COUNT = ARROW_COLUMNS * ARROW_ROWS;
constexpr int MAX_STEP = 3;                         // longer vectors have no picture and are not drawn

// Two maps of arrows: software fills the one that is not on screen, then switches.
// Word i of a map belongs to block i (left to right, then down) and has the layout of a
// block-matching snapshot vector: bits 0-7 signed dx, bits 8-15 signed dy, bit 16 = draw it.
constexpr int MAP_WORDS = 1024;                     // 880 are used; 1024 keeps the address simple
constexpr int SHOWN_BIT = 16;

// control, taken over at the first pixel of a frame
constexpr uint32_t CONTROL_SHOW = 1;                // 0 = video passes unchanged (value after loading)
constexpr uint32_t CONTROL_MAP = 2;                 // 0 = draw map 0, 1 = draw map 1
// status: bits 0-1 = the control bits in use now, bits 8-31 = number of frame starts seen

void flow_overlay(pixel_stream &src, pixel_stream &dst, uint32_t control, uint32_t &status,
                  const uint32_t arrows[2 * MAP_WORDS]);

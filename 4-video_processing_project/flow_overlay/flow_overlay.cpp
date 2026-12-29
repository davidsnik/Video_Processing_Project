#include "flow_overlay.h"
#include "arrow_shapes.h"

// One call handles one pixel; the pipeline accepts a new pixel every clock cycle.
void flow_overlay(pixel_stream &src, pixel_stream &dst, uint32_t control, uint32_t &status,
                  const uint32_t arrows[2 * MAP_WORDS])
{
#pragma HLS INTERFACE axis port=src
#pragma HLS INTERFACE axis port=dst
#pragma HLS INTERFACE s_axilite port=control bundle=control offset=0x10
#pragma HLS INTERFACE s_axilite port=status bundle=control offset=0x18
#pragma HLS INTERFACE s_axilite port=arrows bundle=control offset=0x2000
#pragma HLS INTERFACE ap_ctrl_none port=return
#pragma HLS PIPELINE II=1 style=flp
// Two register stages more than HLS would use: more timing margin for 14 ns of extra video delay
#pragma HLS LATENCY min=6
#pragma HLS BIND_STORAGE variable=ARROW_SHAPES type=rom_1p impl=bram

    // Position of the pixel, kept as counters: no multiplication or division is needed
    static ap_uint<5> inside_x = 0, inside_y = 0;   // inside its 32 x 32 block
    static ap_uint<6> column = 0;                   // block column; stays at 40 right of the grid
    static ap_uint<5> row = 0;                      // block row; stays at 22 below the grid
    static ap_uint<10> row_start = 0;               // number of the first block in this row
    static ap_uint<2> in_use = 0;                   // control bits of the current frame
    static ap_uint<24> frames = 0;

    pixel_t pixel = src.read();
    if (pixel.user) {
        inside_x = inside_y = 0;
        column = 0;
        row = 0;
        row_start = 0;
        in_use = ap_uint<2>(control);
        ++frames;
    }

    // 1. The word of the block this pixel is in
    const bool on_grid = column != ARROW_COLUMNS && row != ARROW_ROWS;
    const ap_uint<10> block = row_start + column;   // up to 920 beside the grid: still inside the map
    const ap_uint<11> address = (ap_uint<1>(in_use[1]), block);
    const ap_uint<32> word = arrows[address];
    const ap_int<8> dx = word.range(7, 0);
    const ap_int<8> dy = word.range(15, 8);

    // 2. The picture. Only right/down vectors are stored, the others are mirrored
    const ap_uint<8> steps_x = dx < 0 ? ap_uint<8>(-dx) : ap_uint<8>(dx);
    const ap_uint<8> steps_y = dy < 0 ? ap_uint<8>(-dy) : ap_uint<8>(dy);
    const ap_uint<5> shape_x = dx < 0 ? ap_uint<5>(~inside_x) : inside_x;       // ~v = 31 - v for 5 bits
    const ap_uint<5> shape_y = dy < 0 ? ap_uint<5>(~inside_y) : inside_y;
    const ap_uint<14> shape_address = (ap_uint<2>(steps_y), ap_uint<2>(steps_x), shape_y, shape_x);
    const ap_uint<2> ink = ARROW_SHAPES[shape_address];

    // 3. The colour. Everything else about the pixel stays as it came in
    const bool draw = in_use[0] && on_grid && word[SHOWN_BIT] && steps_x <= MAX_STEP && steps_y <= MAX_STEP;
    if (draw && ink != INK_NOTHING) {
        const ap_uint<24> colour = ink == INK_ARROW ? ap_uint<24>(ARROW_COLOUR)
                                 : ink == INK_DOT ? ap_uint<24>(DOT_COLOUR) : ap_uint<24>(EDGE_COLOUR);
        pixel.data.range(23, 0) = colour;
    }
    dst.write(pixel);
    status = (frames, ap_uint<6>(0), in_use);

    // 4. Position of the next pixel
    if (pixel.last) {
        inside_x = 0;
        column = 0;
        if (inside_y == BLOCK_PIXELS - 1 && row != ARROW_ROWS) {
            ++row;
            row_start += ARROW_COLUMNS;
        }
        ++inside_y;                                 // 5 bits: 31 + 1 = 0
    } else {
        if (inside_x == BLOCK_PIXELS - 1 && column != ARROW_COLUMNS) ++column;
        ++inside_x;
    }
}

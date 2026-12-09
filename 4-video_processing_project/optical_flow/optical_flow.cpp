#include "optical_flow.h"

void optical_flow(
    pixel_stream &src,
    pixel_stream &dst,
    uint32_t test_mode
)
{
#pragma HLS INTERFACE mode=axis port=src
#pragma HLS INTERFACE mode=axis port=dst

#pragma HLS INTERFACE mode=s_axilite port=test_mode bundle=control
#pragma HLS INTERFACE mode=ap_ctrl_none port=return

#pragma HLS PIPELINE II=1

    pixel_t p = src.read();

    if (test_mode & 1u)
        p.data ^= ap_uint<32>(0x00FFFFFFu);

    dst.write(p);
}
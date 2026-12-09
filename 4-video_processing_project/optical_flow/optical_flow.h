#pragma once

#include <cstdint>
#include <ap_axi_sdata.h>
#include <hls_stream.h>

using pixel_t = ap_axiu<32, 1, 1, 1>;
using pixel_stream = hls::stream<pixel_t>;

void optical_flow(
    pixel_stream &src,
    pixel_stream &dst,
    uint32_t test_mode
);
#include "optical_flow.h"
#include <cassert>
#include <iostream>

int main()
{
    pixel_stream src, dst;
    const int width = 4, height = 3;

    for (int frame = 0; frame < 3; ++frame) {
        uint32_t mode = (frame == 1) ? 1u : 0u;
        for (int y = 0; y < height; ++y) {
            for (int x = 0; x < width; ++x) {
                pixel_t p;
                p.data = 0xA5123400u + frame * 32 + y * width + x;
                p.keep = 0xF;
                p.strb = 0xF;
                p.user = (x == 0 && y == 0);
                p.last = (x == width - 1);
                p.id = 0;
                p.dest = 0;

                src.write(p);
                optical_flow(src, dst, mode);
                assert(!dst.empty());
                pixel_t q = dst.read();
                ap_uint<32> expected = p.data;
                if (mode) expected ^= ap_uint<32>(0x00FFFFFFu);

                assert(q.data == expected);
                assert(q.user == p.user && q.last == p.last);
                assert(q.keep == p.keep && q.strb == p.strb);
                assert(q.id == p.id && q.dest == p.dest);
                assert(src.empty() && dst.empty());
            }
        }
    }
    std::cout << "PASS: bypass, RGB inversion, and sidebands.\n";
    return 0;
}
// Feeds PNG frames through block_matching() and dumps every snapshot.
// argv[1]: list file (one absolute PNG path per line), argv[2]: output text file,
// argv[3] (optional): config_word in hex; when given, CONTROL_CUSTOM_CONFIG is set.
// Output: one line per pair: "older_id newer_id w0 ... w879" (hex words).
#include "block_matching.h"
#include "sm/axipng.h"
#include <fstream>
#include <iostream>
#include <string>
#include <vector>
#include <cstdlib>

int main(int argc, char **argv)
{
    if (argc < 3) { std::cerr << "usage: list out\n"; return 1; }
    std::ifstream list(argv[1]);
    std::vector<std::string> paths;
    for (std::string p; std::getline(list, p);) if (!p.empty()) paths.push_back(p);
    if (paths.size() < 2) { std::cerr << "need 2 frames\n"; return 1; }
    paths.push_back(paths.back());            // one extra frame computes the last pair
    std::ofstream out(argv[2]);
    uint32_t control = CONTROL_RUN, config_word = 0;
    if (argc > 3) { config_word = uint32_t(std::strtoul(argv[3], NULL, 16)); control |= CONTROL_CUSTOM_CONFIG; }
    pixel_stream src, dst;
    static uint32_t snapshot[SNAPSHOT_WORDS];
    uint32_t completed = 0;
    int dumped = 0;
    for (size_t k = 0; k < paths.size(); ++k) {
        unsigned char *img = NULL;
        struct spng_ihdr ihdr;
        if (pngread(paths[k], &img, &ihdr) || ihdr.width != FRAME_WIDTH || ihdr.height != FRAME_HEIGHT) {
            std::cerr << "cannot read 1280x720 PNG: " << paths[k] << "\n"; return 1;
        }
        uint32_t request = k >= 2 ? uint32_t(k) : 0;
        for (int y = 0; y < FRAME_HEIGHT; ++y) {
            for (int x = 0; x < FRAME_WIDTH; ++x) {
                const unsigned char *p = &img[(y * FRAME_WIDTH + x) * 3];
                pixel_t px;
                px.data = uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16);
                px.user = (x == 0 && y == 0);
                px.last = (x == FRAME_WIDTH - 1);
                px.keep = px.strb = 0xF;
                px.id = 0; px.dest = 0;
                src.write(px);
                block_matching(src, dst, control, request, completed, snapshot, config_word);
                dst.read();
            }
        }
        free(img);
        if (k >= 2) {
            if (completed != request) { std::cerr << "frame " << k << ": completed_id " << completed << "\n"; return 1; }
            out << snapshot[0] << " " << snapshot[1];
            for (int i = SNAPSHOT_HEADER_WORDS; i < SNAPSHOT_WORDS; ++i) out << " " << std::hex << snapshot[i] << std::dec;
            out << "\n";
            ++dumped;
        }
        std::cout << "frame " << k << " done\n";
    }
    std::cout << "DUMPED " << dumped << " pairs\n";
    return 0;
}

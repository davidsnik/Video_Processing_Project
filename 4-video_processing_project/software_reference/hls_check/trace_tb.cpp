// Drives block_matching() with a script of register values and dumps the register state.
// Used to check sim_matcher.py (the Python register-level emulator) against the HLS code.
// argv[1]: list file (one absolute PNG path per line; frame f uses line f modulo the list length)
// argv[2]: script file, argv[3]: output trace file.
// Script lines (anything after # is a comment):
//   F control_hex request config_hex   start the next frame with these register values
//   R pixel request                    write request_id just before pixel number `pixel` of this frame
//   C pixel                            checkpoint after pixel number `pixel` of this frame
// A checkpoint is always taken after the last pixel of every frame.
// Trace: one line per checkpoint: "frame pixel completed_id w0 ... w881" (the 882 snapshot words in hex).
#include "block_matching.h"
#include "sm/axipng.h"
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

struct FrameScript {
    uint32_t control, request, config;
    std::map<int, uint32_t> request_at;   // pixel -> new request_id
    std::map<int, bool> checkpoint;       // pixel -> true
};

int main(int argc, char **argv)
{
    if (argc < 4) { std::cerr << "usage: list script out\n"; return 1; }
    std::ifstream list(argv[1]);
    std::vector<std::string> paths;
    for (std::string p; std::getline(list, p);) if (!p.empty()) paths.push_back(p);
    if (paths.empty()) { std::cerr << "empty frame list\n"; return 1; }

    std::vector<FrameScript> script;
    std::ifstream sf(argv[2]);
    for (std::string line; std::getline(sf, line);) {
        size_t hash = line.find('#');
        if (hash != std::string::npos) line = line.substr(0, hash);
        std::istringstream in(line);
        std::string kind;
        if (!(in >> kind)) continue;
        if (kind == "F") {
            FrameScript f;
            std::string control, config;
            in >> control >> f.request >> config;
            f.control = uint32_t(std::strtoul(control.c_str(), NULL, 16));
            f.config = uint32_t(std::strtoul(config.c_str(), NULL, 16));
            script.push_back(f);
        } else if (kind == "R" && !script.empty()) {
            int pixel; uint32_t request;
            in >> pixel >> request;
            script.back().request_at[pixel] = request;
        } else if (kind == "C" && !script.empty()) {
            int pixel;
            in >> pixel;
            script.back().checkpoint[pixel] = true;
        } else {
            std::cerr << "bad script line: " << line << "\n"; return 1;
        }
    }

    std::ofstream out(argv[3]);
    pixel_stream src, dst;
    static uint32_t snapshot[SNAPSHOT_WORDS];
    uint32_t completed = 0;
    const int frame_pixels = FRAME_WIDTH * FRAME_HEIGHT;
    for (size_t f = 0; f < script.size(); ++f) {
        FrameScript &fs = script[f];
        fs.checkpoint[frame_pixels - 1] = true;
        unsigned char *img = NULL;
        struct spng_ihdr ihdr;
        const std::string &path = paths[f % paths.size()];
        if (pngread(path, &img, &ihdr) || ihdr.width != FRAME_WIDTH || ihdr.height != FRAME_HEIGHT) {
            std::cerr << "cannot read 1280x720 PNG: " << path << "\n"; return 1;
        }
        uint32_t request = fs.request;
        for (int n = 0; n < frame_pixels; ++n) {
            std::map<int, uint32_t>::iterator change = fs.request_at.find(n);
            if (change != fs.request_at.end()) request = change->second;
            int x = n % FRAME_WIDTH, y = n / FRAME_WIDTH;
            const unsigned char *p = &img[n * 3];
            pixel_t px;
            px.data = uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16);
            px.user = (n == 0);
            px.last = (x == FRAME_WIDTH - 1);
            px.keep = px.strb = 0xF;
            px.id = 0; px.dest = 0;
            src.write(px);
            block_matching(src, dst, fs.control, request, completed, snapshot, fs.config);
            dst.read();
            if (fs.checkpoint.count(n)) {
                out << f << " " << n << " " << completed << std::hex;
                for (int i = 0; i < SNAPSHOT_WORDS; ++i) out << " " << snapshot[i];
                out << std::dec << "\n";
            }
            (void)y;
        }
        free(img);
        std::cout << "frame " << f << " done\n";
    }
    std::cout << "TRACED " << script.size() << " frames\n";
    return 0;
}

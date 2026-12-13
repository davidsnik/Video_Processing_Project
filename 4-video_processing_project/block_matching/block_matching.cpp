#include "block_matching.h"

// One call receives and forwards one RGBA packet, including its frame and line markers
// In motion mode we also keep every fourth pixel and row as an 8-bit grayscale frame
// While live frame n arrives, three RAM banks hold n, n-1 and n-2
// We compare blocks from n-2 against nearby positions in n-1, trying all 49 shifts
// One enabled call advances the search by one step, with eight pixel differences in parallel
// A pair of motion maps lets us write the new results while displaying the completed map
// Frame n is tinted with motion from n-3 to n-2, so the first three frames stay unchanged
// The pixel pipeline itself has a separate, much shorter latency reported by HLS
//
// Reading order: match_block_reference() in the testbench, block_matching(), match_step(),
// then load_windows() and update_sad_pipeline() for the memory and arithmetic scheduling

// ap_uint<N> is an unsigned N-bit value, ap_int<N> is signed
using gray_t = ap_uint<8>; // One grayscale pixel ranges from 0 to 255

// SAD adds the absolute pixel differences, so a smaller score is a better match
constexpr int SAD_BITS = 14; // 8 * 8 * 255 = 16320 is the largest possible block score
using sad_t = ap_uint<SAD_BITS>;
constexpr int NO_MATCH_SAD = (1 << SAD_BITS) - 1; // 16383 is larger than any real score

// Pack dx into bits 3:0, dy into 7:4, and the show-motion flag into bit 8
// Each signed displacement gets a 4-bit nibble so packing and unpacking stay simple
using motion_t = ap_uint<9>;
constexpr int SHOW_MOTION_BIT = 8;

constexpr int FRAME_BANK_COUNT = 3; // One frame being captured and two being compared
constexpr int MOTION_MAP_COUNT = 2; // Show one completed map while building the next
constexpr int HISTORY_FRAME_COUNT = 2; // Matching needs two complete earlier frames

// This is a scheduling margin for the current hardware, not an image parameter
// Wait 12 accepted pixels so pending reads and the 8-step SAD pipeline can finish
constexpr int PIPELINE_GUARD = 12;

// These are tag-array indices consumed by the accumulator and winner comparison
// The stage table below shows why they are one less than the corresponding step number
constexpr int BLOCK_SUM_TAG = 5;
constexpr int WINNER_TAG = 6;
constexpr int SAD_TAG_COUNT = WINNER_TAG + 1;

// For each block we load both windows, compare candidates, then save the winner
enum Phase { IDLE, LOAD_BLOCK, LOAD_SEARCH, WAIT_LOAD, SEARCH, DRAIN, WRITE_VECTOR };

struct MatcherState {
    Phase phase;
    ap_uint<6> block_x; // 6 bits cover block columns 0 to 39
    ap_uint<5> block_y; // 5 bits cover block rows 0 to 21

    ap_uint<4> load_x, load_y; // 4 bits cover window positions 0 to 13

    ap_uint<3> candidate_row; // 3 bits select one of the 8 block rows
    ap_int<4> dx, dy, best_dx, best_dy; // Signed shifts in working-image pixels, using the packed vector width

    sad_t partial_sad, best_sad, second_sad;
    gray_t min_pixel, max_pixel;
    ap_uint<4> wait_count; // Counts the 12 guard steps from 0 to 11
};

// These markers keep each row paired with its candidate shift as it moves through the pipeline
struct RowTag {
    bool valid, first_row, last_row;
    ap_int<4> dx, dy;
};

struct LoadRequest {
    ap_int<10> x, y; // 10 signed bits cover -512 to 511, including the 320-wide image and its border
    ap_uint<4> local_x, local_y; // Destination position in the 14 x 14 window
    bool valid, from_reference;
};

static void begin_block(MatcherState &state)
{
#pragma HLS INLINE // Inline this helper into the caller
    // Start loading here, then let the SAD pipeline reset its best scores on the first load step
    // This keeps score initialisation and score updates in the same part of the circuit
    state.phase = LOAD_BLOCK;
    state.load_x = state.load_y = 0;
}

static gray_t grayscale(ap_uint<32> rgba)
{
#pragma HLS INLINE // Inline this helper into the caller
    gray_t red = rgba.range(7, 0);
    gray_t green = rgba.range(15, 8);
    gray_t blue = rgba.range(23, 16);
    // Approximate 0.299*R + 0.587*G + 0.114*B using weights scaled by 256
    // 77 + 150 + 29 = 256, so the largest weighted sum is 255 * 256 = 65280
    ap_uint<16> weighted = 77 * red + 150 * green + 29 * blue;
    return weighted >> 8; // Divide by 256 to get back to the 0 to 255 range
}

// This is the pipelined version of the reference function's inner SAD loops
// A step is one enabled call, not necessarily one physical clock if the stream stalls
// Follow one candidate row launched on step k
//
// Step    Stored result for that row                 Tag after the step
// k       reference_row and search_row               tags[0]
// k + 1   reference_pixels and candidate_pixels      tags[1]
// k + 2   eight absolute differences                 tags[2]
// k + 3   four pair sums                             tags[3]
// k + 4   two quad sums                              tags[4]
// k + 5   row_sum                                   tags[5]
// k + 6   candidate_sad, complete on the last row    tags[6]
// k + 7   update the best and second-best scores     consume tags[6]
//
// All stages overlap on different rows, with static registers carrying results between calls
// Each tag carries dx, dy and row markers alongside its data, including an invalid flag
// for candidates outside the image and for empty pipeline slots
static void update_sad_pipeline(MatcherState &state,
                               gray_t reference_block[BLOCK_SIZE][BLOCK_SIZE],
                               gray_t search_window[SEARCH_SIZE][SEARCH_SIZE],
                               bool restart, bool enable)
{
#pragma HLS INLINE // Inline this helper into the caller
    static gray_t reference_row[BLOCK_SIZE], search_row[SEARCH_SIZE];
    static gray_t reference_pixels[BLOCK_SIZE], candidate_pixels[BLOCK_SIZE], differences[BLOCK_SIZE];
    static ap_uint<9> pair_sum[BLOCK_SIZE / 2]; // 4 pairs, each at most 2 * 255 = 510
    static ap_uint<10> quad_sum[BLOCK_SIZE / 4]; // 2 groups of four, each at most 4 * 255 = 1020
    static ap_uint<11> row_sum; // All 8 differences total at most 8 * 255 = 2040
    static sad_t candidate_sad;
    static RowTag tags[SAD_TAG_COUNT] = {};
#pragma HLS ARRAY_PARTITION variable=reference_row complete // Give each reference pixel its own register so we can read all 8 together
#pragma HLS ARRAY_PARTITION variable=search_row complete // Give each search-row pixel its own register so we can select a shifted row
#pragma HLS ARRAY_PARTITION variable=reference_pixels complete // Keep the 8 reference pixels available in parallel
#pragma HLS ARRAY_PARTITION variable=candidate_pixels complete // Keep the 8 candidate pixels available in parallel
#pragma HLS ARRAY_PARTITION variable=differences complete // Keep the 8 differences available to the adders in parallel
#pragma HLS ARRAY_PARTITION variable=pair_sum complete // Give each pair sum its own register
#pragma HLS ARRAY_PARTITION variable=quad_sum complete // Give each group-of-four sum its own register
#pragma HLS ARRAY_PARTITION variable=tags complete // Give each pipeline stage its own tag register
    if (restart) {
        for (int i = 0; i < SAD_TAG_COUNT; ++i) {
#pragma HLS UNROLL // Clear every stage's valid flag in parallel
            tags[i].valid = false;
        }
        return;
    }
    if (!enable) return;

    // Update from the output backwards so C++ reads each old register value before replacing it
    // Moving these assignments into forward order would use new data with old tags

    // Step k + 7: only the last row represents a complete candidate score
    // Reset on the first loading step, after begin_block() has selected the next block
    if (state.phase == LOAD_BLOCK && state.load_x == 0 && state.load_y == 0) {
        state.best_sad = state.second_sad = NO_MATCH_SAD;
        state.best_dx = state.best_dy = 0;
    } else if (tags[WINNER_TAG].valid && tags[WINNER_TAG].last_row) {
        // Keep the first winner on a tie, but record the equal runner-up so confidence rejects it
        if (candidate_sad < state.best_sad) {
            state.second_sad = state.best_sad;
            state.best_sad = candidate_sad;
            state.best_dx = tags[WINNER_TAG].dx;
            state.best_dy = tags[WINNER_TAG].dy;
        } else if (candidate_sad < state.second_sad) {
            state.second_sad = candidate_sad;
        }
    }
    // Step k + 6: accumulate eight row sums, starting a fresh total on the first row
    if (tags[BLOCK_SUM_TAG].valid) {
        sad_t total = tags[BLOCK_SUM_TAG].first_row ? sad_t(row_sum) : sad_t(state.partial_sad + row_sum);
        state.partial_sad = total;
        candidate_sad = total;
    }
    // Steps k + 5, k + 4 and k + 3: reduce eight differences to one row sum
    // Widen before adding so each sum has room for the carry bit
    row_sum = ap_uint<11>(quad_sum[0]) + quad_sum[1];
    for (int i = 0; i < BLOCK_SIZE / 4; ++i) {
#pragma HLS UNROLL // Build the two group-of-four adders in parallel
        quad_sum[i] = ap_uint<10>(pair_sum[2 * i]) + pair_sum[2 * i + 1];
    }
    for (int i = 0; i < BLOCK_SIZE / 2; ++i) {
#pragma HLS UNROLL // Build the four pair adders in parallel
        pair_sum[i] = ap_uint<9>(differences[2 * i]) + differences[2 * i + 1];
    }
    // Steps k + 2 and k + 1: use the old pixel registers, then select the next eight pixels
    for (int i = 0; i < BLOCK_SIZE; ++i) {
#pragma HLS UNROLL // Build all eight pixel-difference paths in parallel
        differences[i] = reference_pixels[i] >= candidate_pixels[i]
            ? gray_t(reference_pixels[i] - candidate_pixels[i])
            : gray_t(candidate_pixels[i] - reference_pixels[i]);
        reference_pixels[i] = reference_row[i];
        // The newest tag belongs to the row selected on the previous step
        candidate_pixels[i] = search_row[i + int(tags[0].dx) + SEARCH_RADIUS];
    }
    // Step k: fetch one reference row and the search row selected by dy
    RowTag next = {};
    if (state.phase == SEARCH) {
        // A 3-pixel search is smaller than an 8-pixel block, so only edge blocks can run out of image
        bool inside = !(state.block_x == 0 && state.dx < 0) &&
                      !(state.block_y == 0 && state.dy < 0) &&
                      !(state.block_x == BLOCK_COLS - 1 && state.dx > WORK_WIDTH % BLOCK_SIZE) &&
                      !(state.block_y == BLOCK_ROWS - 1 && state.dy > WORK_HEIGHT % BLOCK_SIZE);
        // Still spend 8 rows on candidates outside the image, but mark their results invalid
        // This keeps the search counters simple
        // The bottom edge has WORK_HEIGHT % BLOCK_SIZE spare rows beyond its last complete block
        for (int i = 0; i < BLOCK_SIZE; ++i) {
#pragma HLS UNROLL // Copy all eight pixels of the reference row in parallel
            reference_row[i] = reference_block[int(state.candidate_row)][i];
        }
        for (int i = 0; i < SEARCH_SIZE; ++i) {
#pragma HLS UNROLL // Copy all fourteen pixels of the search row in parallel
            search_row[i] = search_window[int(state.candidate_row) + int(state.dy) + SEARCH_RADIUS][i];
        }
        next.valid = inside;
        next.first_row = state.candidate_row == 0;
        next.last_row = state.candidate_row == BLOCK_SIZE - 1;
        next.dx = state.dx;
        next.dy = state.dy;
    }
    // DRAIN launches invalid tags but keeps shifting older valid rows through to the winner
    for (int i = SAD_TAG_COUNT - 1; i > 0; --i) {
#pragma HLS UNROLL // Shift all tag registers in parallel
        tags[i] = tags[i - 1];
    }
    tags[0] = next;
}

// Move a pixel request through address calculation, the RAM read, then the window write
// A request issued on step k gets its address on k+1, its sample on k+2, and is stored on k+3
// The static registers carry both the pixel and its destination through those steps
// As in the SAD pipeline, update the oldest stage first
static void load_windows(MatcherState &state, gray_t frame_banks[FRAME_BANK_COUNT][WORK_WIDTH * WORK_HEIGHT],
                         unsigned older_frame_bank, unsigned newer_frame_bank,
                         gray_t reference_block[BLOCK_SIZE][BLOCK_SIZE],
                         gray_t search_window[SEARCH_SIZE][SEARCH_SIZE],
                         LoadRequest &request, bool restart, bool enable)
{
#pragma HLS INLINE // Inline this helper into the caller
    static gray_t load_sample;
    static ap_uint<4> load_x, load_y; // Window coordinates travel with the loaded pixel
    static bool load_valid = false, load_reference = false;
    static ap_uint<16> read_address; // 320 * 180 = 57600 pixel addresses fit in 16 bits
    static ap_uint<4> read_x, read_y; // 4 bits cover positions 0 to 13 in the window
    static bool read_valid = false, read_inside = false, read_reference = false;
    if (restart) {
        load_valid = request.valid = read_valid = false;
        return;
    }
    if (!enable) return;

    if (load_valid) {
        if (load_reference) {
            reference_block[int(load_y)][int(load_x)] = load_sample;
            bool first_pixel = load_x == 0 && load_y == 0;
            if (first_pixel || load_sample < state.min_pixel) state.min_pixel = load_sample;
            if (first_pixel || load_sample > state.max_pixel) state.max_pixel = load_sample;
        } else {
            search_window[int(load_y)][int(load_x)] = load_sample;
        }
    }
    load_sample = read_valid && read_inside ?
        frame_banks[read_reference ? older_frame_bank : newer_frame_bank][int(read_address)] : gray_t(0);
    load_valid = read_valid;
    load_reference = read_reference;
    load_x = read_x;
    load_y = read_y;
    read_address = int(request.y) * WORK_WIDTH + int(request.x);
    read_inside = request.x >= 0 && request.x < WORK_WIDTH &&
                  request.y >= 0 && request.y < WORK_HEIGHT;
    read_valid = request.valid;
    read_reference = request.from_reference;
    read_x = request.local_x;
    read_y = request.local_y;
    request.valid = false;
}

// Queue one pixel from the reference block or its larger search window
static void request_window_pixel(MatcherState &state, LoadRequest &request)
{
#pragma HLS INLINE // Inline this helper into the caller
    const int origin_x = int(state.block_x) * BLOCK_SIZE;
    const int origin_y = int(state.block_y) * BLOCK_SIZE;
    bool reference_load = state.phase == LOAD_BLOCK;
    int x = origin_x + int(state.load_x) - (reference_load ? 0 : SEARCH_RADIUS);
    int y = origin_y + int(state.load_y) - (reference_load ? 0 : SEARCH_RADIUS);
    request.x = x;
    request.y = y;
    request.local_x = state.load_x;
    request.local_y = state.load_y;
    request.valid = true;
    request.from_reference = reference_load;

    bool end_x = reference_load ? state.load_x == BLOCK_SIZE - 1 : state.load_x == SEARCH_SIZE - 1;
    bool end_y = reference_load ? state.load_y == BLOCK_SIZE - 1 : state.load_y == SEARCH_SIZE - 1;
    if (end_x) {
        state.load_x = 0;
        if (end_y) {
            state.load_y = 0;
            state.phase = reference_load ? LOAD_SEARCH : WAIT_LOAD;
            state.wait_count = 0;
            state.dx = state.dy = -SEARCH_RADIUS;
            state.candidate_row = 0;
            state.partial_sad = 0;
        } else {
            ++state.load_y;
        }
    } else {
        ++state.load_x;
    }
}

static void advance_search(MatcherState &state)
{
#pragma HLS INLINE // Inline this helper into the caller
    if (state.candidate_row == BLOCK_SIZE - 1) {
        state.candidate_row = 0;
        if (state.dx == SEARCH_RADIUS) {
            state.dx = -SEARCH_RADIUS;
            if (state.dy == SEARCH_RADIUS) {
                state.phase = DRAIN;
                state.wait_count = 0;
            } else {
                ++state.dy;
            }
        } else {
            ++state.dx;
        }
    } else {
        ++state.candidate_row;
    }
}

static bool should_show_motion(const MatcherState &state)
{
#pragma HLS INLINE // Inline this helper into the caller
    bool textured = int(state.max_pixel) - int(state.min_pixel) >= MIN_CONTRAST;
    bool distinct_match = int(state.second_sad) - int(state.best_sad) >= MIN_SAD_GAP;
    bool close_match = state.best_sad <= BLOCK_SIZE * BLOCK_SIZE * MAX_MEAN_SAD;
    bool moving = state.best_dx != 0 || state.best_dy != 0;
    bool confident_match = textured && distinct_match && close_match;
    // A confident stationary match is useful, but we deliberately leave that block uncoloured
    return confident_match && moving;
}

// Advance one step of the block search for each enabled pixel invocation
// For each block: LOAD_BLOCK, LOAD_SEARCH, WAIT_LOAD, SEARCH, DRAIN, then WRITE_VECTOR
// SEARCH launches eight rows for each shift, with dx changing first and dy second
// After the last block we stay IDLE until the next frame starts
static void match_step(gray_t frame_banks[FRAME_BANK_COUNT][WORK_WIDTH * WORK_HEIGHT],
                       unsigned older_frame_bank, unsigned newer_frame_bank,
                       motion_t motion_maps[MOTION_MAP_COUNT][BLOCK_COUNT], bool write_map_bank, bool restart, bool enable)
{
#pragma HLS INLINE // Inline this helper into the caller
    static gray_t reference_block[BLOCK_SIZE][BLOCK_SIZE];
    static gray_t search_window[SEARCH_SIZE][SEARCH_SIZE];
#pragma HLS ARRAY_PARTITION variable=reference_block complete dim=0 // Split both array dimensions into registers so a whole row is readable at once
#pragma HLS ARRAY_PARTITION variable=search_window complete dim=0 // Split both array dimensions into registers so any search row is readable at once
#pragma HLS RESET variable=reference_block off // Skip clearing this window on reset, it gets fully loaded before use
#pragma HLS RESET variable=search_window off // Skip clearing this window on reset, it gets fully loaded before use
    // The guard gives writes time to finish before search starts reading these windows
#pragma HLS DEPENDENCE variable=reference_block inter false // Tell HLS calls can overlap because the guard prevents read/write collisions
#pragma HLS DEPENDENCE variable=search_window inter false // Tell HLS calls can overlap because the guard prevents read/write collisions

    static MatcherState state = {};
    static LoadRequest request = {};
    static bool show_motion = false;
    // The helpers update registers below, but the controller acts on their values at entry
    const MatcherState state_before_step = state;

    update_sad_pipeline(state, reference_block, search_window, restart, enable);
    load_windows(state, frame_banks, older_frame_bank, newer_frame_bank,
                 reference_block, search_window, request, restart, enable);

    if (restart) {
        state.block_x = state.block_y = 0;
        begin_block(state);
        if (!enable) state.phase = IDLE;
        return;
    }
    if (!enable) return;

    // Only one of these actions runs on each step
    switch (state_before_step.phase) {
    case WAIT_LOAD:
    case DRAIN: {
        // WAIT_LOAD lets the final RAM writes settle before the search reads the windows
        // DRAIN lets the final SAD reach the winner and the display decision register
        // Both guards keep their existing 12-step margin
        if (state.wait_count == PIPELINE_GUARD - 1) {
            state.phase = state_before_step.phase == WAIT_LOAD ? SEARCH : WRITE_VECTOR;
        } else {
            ++state.wait_count;
        }
        break;
    }
    case SEARCH:
        advance_search(state);
        break;
    case WRITE_VECTOR: {
        motion_t motion = 0;
        motion.range(3, 0) = state_before_step.best_dx;
        motion.range(7, 4) = state_before_step.best_dy;
        motion[SHOW_MOTION_BIT] = show_motion;
        motion_maps[int(write_map_bank)][int(state.block_y) * BLOCK_COLS + int(state.block_x)] = motion;
        if (state.block_x == BLOCK_COLS - 1) {
            state.block_x = 0;
            if (state.block_y == BLOCK_ROWS - 1) {
                state.phase = IDLE;
            } else {
                ++state.block_y;
                begin_block(state);
            }
        } else {
            ++state.block_x;
            begin_block(state);
        }
        break;
    }
    case LOAD_BLOCK:
    case LOAD_SEARCH:
        request_window_pixel(state, request);
        break;
    case IDLE:
        break;
    }
    // This uses scores from entry, so it follows the winner update by one step
    // WRITE_VECTOR uses the saved decision from the previous call, keeping confidence logic
    // out of the map-write path, and DRAIN gives both updates time to finish
    show_motion = should_show_motion(state_before_step);
}

// Use red for horizontal motion and green for vertical motion
// Keep half the original colour so you can still see the scene underneath
static ap_uint<32> visualize(ap_uint<32> rgba, motion_t motion)
{
#pragma HLS INLINE // Inline this helper into the caller
    // These are display choices, not part of the block-matching calculation
    constexpr int DIRECTION_BIAS = 64; // Keeps negative displacements above zero
    constexpr int COLOUR_PER_PIXEL = 16; // One working-image pixel of motion changes the colour by 16
    constexpr int BLUE_BIAS = 32; // Gives moving blocks a small blue tint too

    if (motion[SHOW_MOTION_BIT]) {
        ap_int<4> dx = motion.range(3, 0);
        ap_int<4> dy = motion.range(7, 4);
        gray_t red = rgba.range(7, 0);
        gray_t green = rgba.range(15, 8);
        gray_t blue = rgba.range(23, 16);
        // Half the colour is at most 127 and the motion tint is between 16 and 112, so one byte is enough
        rgba.range(7, 0) = (red >> 1) + DIRECTION_BIAS + COLOUR_PER_PIXEL * int(dx);
        rgba.range(15, 8) = (green >> 1) + DIRECTION_BIAS + COLOUR_PER_PIXEL * int(dy);
        rgba.range(23, 16) = (blue >> 1) + BLUE_BIAS;
    }
    return rgba;
}

void block_matching(pixel_stream &src, pixel_stream &dst, uint32_t test_mode)
{
#pragma HLS INTERFACE mode=axis port=src // Receive video over AXI Stream with ready/valid flow control
#pragma HLS INTERFACE mode=axis port=dst // Send video over AXI Stream with ready/valid flow control
#pragma HLS INTERFACE mode=s_axilite port=test_mode bundle=control offset=0x10 // Expose the mode register to the CPU at byte offset 0x10
#pragma HLS INTERFACE mode=ap_ctrl_none port=return // Run continuously without a start/done handshake
#pragma HLS PIPELINE II=1 style=flp // Aim for one pixel per clock and let queued pixels drain when input pauses

    // The capture bank is separate from the two completed frames used by the matcher
    static gray_t frame_banks[FRAME_BANK_COUNT][WORK_WIDTH * WORK_HEIGHT];
#pragma HLS ARRAY_PARTITION variable=frame_banks complete dim=1 // Separate the frame banks so capture and matching can access different banks
#pragma HLS BIND_STORAGE variable=frame_banks type=ram_s2p impl=bram // Use block RAM with one read port and one write port per bank
#pragma HLS RESET variable=frame_banks off // Leave RAM contents alone on reset, history flags decide what is usable
    static motion_t motion_maps[MOTION_MAP_COUNT][BLOCK_COUNT];
#pragma HLS ARRAY_PARTITION variable=motion_maps complete dim=1 // Separate the display map from the map being written
#pragma HLS BIND_STORAGE variable=motion_maps type=ram_s2p impl=bram // Use block RAM with one read port and one write port per map
#pragma HLS RESET variable=motion_maps off // Leave map contents alone on reset, display_map_ready prevents stale output
    // Each block needs 8*8 reference reads, 14*14 search reads, and 7*7 candidates with 8 rows each
    // Add two 12-step guards and one result write: 64 + 196 + 392 + 24 + 1 = 677 steps
    // 880 blocks take 595760 steps, below the 1280*720 - 1 = 921599 pixels after the frame-start pixel
    // Stalls pause capture and matching together, so the map still finishes before the next swap
#pragma HLS DEPENDENCE variable=frame_banks inter false // Allow calls to overlap because capture and matching use different banks
#pragma HLS DEPENDENCE variable=motion_maps inter false // Allow calls to overlap because reading and writing use different maps
    static ap_uint<11> pixel_x = 0; // 11 bits hold columns 0 to 1279 plus the out-of-range value 1280
    static ap_uint<10> pixel_y = 0; // 10 bits hold rows 0 to 719 plus the out-of-range value 720
    static ap_uint<2> capture_frame_bank = 0, history_frames = 0; // Both range from 0 to 2
    static ap_uint<3> frame_mode = 0; // One bit each for invert, flow and reset
    static bool frame_geometry_ok = false, frame_complete = false;
    static bool display_map_bank = false, display_map_ready = false;

    pixel_t pixel = src.read();
    if (pixel.user) {
        // At SOF, keep history only if a complete valid frame finished with matching enabled
        // Disabling matching, resetting history or a malformed frame makes us refill the history
        bool was_matching = (frame_mode & MODE_FLOW) && !(frame_mode & MODE_RESET);
        bool keep_matching = (test_mode & MODE_FLOW) && !(test_mode & MODE_RESET);
        bool continuing = frame_geometry_ok && frame_complete && was_matching && keep_matching;
        if (continuing) {
            capture_frame_bank = capture_frame_bank == FRAME_BANK_COUNT - 1 ? 0 : int(capture_frame_bank) + 1;
            if (history_frames == HISTORY_FRAME_COUNT) {
                // The search completed during the previous frame, so its map is now safe to show
                display_map_bank = !display_map_bank;
                display_map_ready = true;
            }
            if (history_frames < HISTORY_FRAME_COUNT) ++history_frames;
        } else {
            capture_frame_bank = history_frames = 0;
            display_map_ready = false;
        }
        frame_mode = test_mode & MODE_MASK;
        pixel_x = pixel_y = 0;
        frame_geometry_ok = true;
        frame_complete = false;
    }

    // Keep forwarding video even if a bad line length makes this frame unusable for matching
    bool inside_frame = pixel_x < FRAME_WIDTH && pixel_y < FRAME_HEIGHT;
    bool correct_line_end = bool(pixel.last) == (pixel_x == FRAME_WIDTH - 1);
    if (!inside_frame || !correct_line_end) frame_geometry_ok = false;
    bool matching_enabled = (frame_mode & MODE_FLOW) && !(frame_mode & MODE_RESET) && frame_geometry_ok;
    if (matching_enabled) {
        // Capture brightness before applying any display effect to the live pixel
        if ((pixel_x % DOWNSAMPLE) == 0 && (pixel_y % DOWNSAMPLE) == 0) {
            int index = (int(pixel_y) / DOWNSAMPLE) * WORK_WIDTH + int(pixel_x) / DOWNSAMPLE;
            frame_banks[int(capture_frame_bank)][index] = grayscale(pixel.data);
        }

        // Apply the older, completed map to the live RGB image at the same block coordinates
        if (display_map_ready && pixel_y < BLOCK_ROWS * VIDEO_BLOCK_SIZE) {
            int index = (int(pixel_y) / VIDEO_BLOCK_SIZE) * BLOCK_COLS +
                        int(pixel_x) / VIDEO_BLOCK_SIZE;
            pixel.data = visualize(pixel.data, motion_maps[int(display_map_bank)][index]);
        }
    }
    // In the three-bank ring, the next bank holds the older frame and the previous bank holds the newer one
    unsigned older_frame_bank = capture_frame_bank == FRAME_BANK_COUNT - 1 ? 0 : unsigned(capture_frame_bank) + 1;
    unsigned newer_frame_bank = capture_frame_bank == 0 ? FRAME_BANK_COUNT - 1 : unsigned(capture_frame_bank) - 1;
    match_step(frame_banks, older_frame_bank, newer_frame_bank, motion_maps, !display_map_bank,
               bool(pixel.user), matching_enabled && history_frames == HISTORY_FRAME_COUNT);
    if (frame_mode & MODE_INVERT) pixel.data ^= ap_uint<32>(0x00FFFFFFu); // Flip the lower 24 RGB bits only
    dst.write(pixel); // Keep the upper byte and all stream markers with their pixel

    if (pixel.last) {
        if (pixel_x == FRAME_WIDTH - 1 && pixel_y == FRAME_HEIGHT - 1) frame_complete = true;
        pixel_x = 0;
        if (pixel_y < FRAME_HEIGHT) ++pixel_y;
    } else if (pixel_x < FRAME_WIDTH) {
        ++pixel_x;
    }
}

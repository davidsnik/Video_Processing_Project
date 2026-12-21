#include "block_matching.h"

// Each call handles one incoming pixel, forwards it unchanged, and advances the search
// Keep every fourth pixel and row as a smaller grayscale image for matching
// Three separate frame memories let us capture one image while comparing the previous two
// For example, while frame 2 arrives, we compare frame 0 with frame 1
//
// Python writes a new request ID through AXI-Lite, the connection used to read and write controls
// At a frame start with two earlier frames ready, we start saving that pair's 880 vectors
// Set completed_id to the request ID only after all vectors and both frame IDs are in memory
// Keep those results unchanged until the next request, so Python can read at its own pace
//
// Start with match_block_reference() in the testbench to understand the algorithm
// Then read block_matching() for frame handling and match_step() for the order of the work
// Read load_windows() and update_sad_pipeline() last for the details of how the hardware overlaps steps

// ap_uint<N> is an unsigned N-bit value, ap_int<N> is signed
using gray_t = ap_uint<8>; // One grayscale pixel ranges from 0 to 255

// SAD adds the absolute pixel differences, so a smaller score is a better match
constexpr int SAD_BITS = 14; // 8 * 8 * 255 = 16320 is the largest possible block score
using sad_t = ap_uint<SAD_BITS>;
constexpr int NO_MATCH_SAD = (1 << SAD_BITS) - 1; // 16383 is larger than any real score

// Hold one set of settings for the whole map, even if Python changes the register midway
struct MatchSettings {
    ap_uint<8> min_contrast;
    sad_t min_sad_gap;
    ap_uint<8> max_mean_sad;
    ap_uint<2> radius;
};

static MatchSettings decode_settings(uint32_t config_word)
{
#pragma HLS INLINE // Decode the register with wiring rather than a separate hardware block
    ap_uint<32> word = config_word;
    MatchSettings settings;
    settings.min_contrast = word.range(7, 0);
    settings.min_sad_gap = word.range(21, 8);
    settings.max_mean_sad = word.range(29, 22);
    settings.radius = word.range(31, 30);
    return settings;
}

constexpr int FRAME_BANK_COUNT = 3; // One frame being captured and two being compared
constexpr int HISTORY_FRAME_COUNT = 2; // Matching needs two complete earlier frames

// Wait 12 matching steps after loading, after searching, and before reporting results ready
// This gives reads, calculations and writes already in progress time to finish
constexpr int PIPELINE_GUARD = 12;

// Each row carries a tag telling us which candidate shift it belongs to
// Use tag 5 when adding a row score to the block total, and tag 6 when checking the winner
// The table above update_sad_pipeline() shows how these tag positions line up with the scores
constexpr int BLOCK_SUM_TAG = 5;
constexpr int WINNER_TAG = 6;
constexpr int SAD_TAG_COUNT = WINNER_TAG + 1;

// The search moves through these phases over many incoming pixels
// For each block, load its pixels, compare possible shifts, and save the best one
enum Phase {
    IDLE, LOAD_BLOCK, LOAD_SEARCH, WAIT_LOAD, SEARCH, DRAIN, WRITE_VECTOR,
    WRITE_OLDER_ID, WRITE_NEWER_ID, PUBLISH_MAP
};

// Remember where we are in the search so the next call can continue from here
struct MatcherState {
    Phase phase;
    ap_uint<6> block_x; // 6 bits cover block columns 0 to 39
    ap_uint<5> block_y; // 5 bits cover block rows 0 to 21

    ap_uint<4> load_x, load_y; // 4 bits cover window positions 0 to 13

    ap_uint<3> candidate_row; // 3 bits select one of the 8 block rows
    ap_int<4> dx, dy, best_dx, best_dy; // Signed shifts from -3 to 3 in working-image pixels

    sad_t partial_sad, best_sad, second_sad;
    gray_t min_pixel, max_pixel;
    ap_uint<4> wait_count; // Counts the 12 guard steps from 0 to 11
};

// A tag is a label that travels with a row as its score is calculated
// valid says whether to use that row, first_row and last_row mark the start and end of a block
struct RowTag {
    bool valid, first_row, last_row;
    ap_int<4> dx, dy;
};

// Describe one pixel we want to read and where to put it in the local block or search window
struct LoadRequest {
    ap_int<10> x, y; // 10 signed bits cover -512 to 511, including the 320-wide image and its border
    ap_uint<4> local_x, local_y; // Destination position in the 14 x 14 window
    bool valid, from_reference;
};

static void begin_block(MatcherState &state)
{
#pragma HLS INLINE // Put this helper inside the calling hardware block
    // Start at the top-left pixel of the next block
    // update_sad_pipeline() clears the best scores on the following call, when loading begins
    state.phase = LOAD_BLOCK;
    state.load_x = state.load_y = 0;
}

static gray_t grayscale(ap_uint<32> rgba)
{
#pragma HLS INLINE // Put this helper inside the calling hardware block
    gray_t red = rgba.range(7, 0);
    gray_t green = rgba.range(15, 8);
    gray_t blue = rgba.range(23, 16);
    // Approximate 0.299*R + 0.587*G + 0.114*B using weights scaled by 256
    // 77 + 150 + 29 = 256, so the largest weighted sum is 255 * 256 = 65280
    ap_uint<16> weighted = 77 * red + 150 * green + 29 * blue;
    return weighted >> 8; // Divide by 256 to get back to the 0 to 255 range
}

// Do the same SAD calculation as the reference function, split across small stages
// The stages work on different rows at the same time, which is what pipelining means here
// A step is one call with enable set, so progress pauses if the video stream stops
// Follow a single row entering on step k, where k is just the starting step number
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
// static variables keep their values between calls and become storage in the hardware
// The tags move at the same pace as the scores so each score keeps the right dx and dy
// valid is false for shifts outside the image and for stages with no useful row yet
static void update_sad_pipeline(MatcherState &state,
                               gray_t reference_block[BLOCK_SIZE][BLOCK_SIZE],
                               gray_t search_window[SEARCH_SIZE][SEARCH_SIZE],
                               const MatchSettings &settings, bool restart, bool enable)
{
#pragma HLS INLINE // Put this helper inside the calling hardware block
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

    // Use the previous call's results before calculating their replacements
    // For example, calculate row_sum from the old quad_sum before updating quad_sum
    // This is why the code goes backwards through the stages in the table

    // Step k + 7: after all eight rows, compare this candidate's total with the best so far
    // When loading a new block, forget the previous block's winners instead
    if (state.phase == LOAD_BLOCK && state.load_x == 0 && state.load_y == 0) {
        state.best_sad = state.second_sad = NO_MATCH_SAD;
        state.best_dx = state.best_dy = 0;
    } else if (tags[WINNER_TAG].valid && tags[WINNER_TAG].last_row) {
        // Keep the first winner on a tie, the confidence check can reject the equal runner-up
        if (candidate_sad < state.best_sad) {
            state.second_sad = state.best_sad;
            state.best_sad = candidate_sad;
            state.best_dx = tags[WINNER_TAG].dx;
            state.best_dy = tags[WINNER_TAG].dy;
        } else if (candidate_sad < state.second_sad) {
            state.second_sad = candidate_sad;
        }
    }
    // Step k + 6: add this row to the block total, starting from zero for each new candidate
    if (tags[BLOCK_SUM_TAG].valid) {
        sad_t total = tags[BLOCK_SUM_TAG].first_row ? sad_t(row_sum) : sad_t(state.partial_sad + row_sum);
        state.partial_sad = total;
        candidate_sad = total;
    }
    // Steps k + 5, k + 4 and k + 3: reduce eight differences to one row sum
    // Use one more bit for the result so adding two values cannot overflow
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
        // tags[0].dx tells us which eight pixels to take from the row saved on the previous call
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
        // Try eight rows for every shift, but ignore the score if that shifted block is outside the image
        // Keeping the same number of steps for every shift makes the counters simpler
        // The bottom edge has four extra grayscale rows that a shifted block can still use
        for (int i = 0; i < BLOCK_SIZE; ++i) {
#pragma HLS UNROLL // Copy all eight pixels of the reference row in parallel
            reference_row[i] = reference_block[int(state.candidate_row)][i];
        }
        for (int i = 0; i < SEARCH_SIZE; ++i) {
#pragma HLS UNROLL // Copy all fourteen pixels of the search row in parallel
            search_row[i] = search_window[int(state.candidate_row) + int(state.dy) + SEARCH_RADIUS][i];
        }
        // Keep all 49 time slots but only let candidates within the chosen radius compete
        int radius = int(settings.radius);
        bool within_radius = int(state.dx) >= -radius && int(state.dx) <= radius &&
                             int(state.dy) >= -radius && int(state.dy) <= radius;
        next.valid = inside && within_radius;
        next.first_row = state.candidate_row == 0;
        next.last_row = state.candidate_row == BLOCK_SIZE - 1;
        next.dx = state.dx;
        next.dy = state.dy;
    }
    // During DRAIN, stop adding new rows but let rows already being calculated reach the winner check
    for (int i = SAD_TAG_COUNT - 1; i > 0; --i) {
#pragma HLS UNROLL // Shift all tag registers in parallel
        tags[i] = tags[i - 1];
    }
    tags[0] = next;
}

// Copy requested pixels from a stored frame into the small arrays used by the search
// A request made on step k gets its address on k+1, its pixel on k+2, and is stored on k+3
// Keep the destination coordinates alongside the pixel so it ends up in the right place
// Finish the oldest read first, then move the newer reads along by one step
static void load_windows(MatcherState &state, gray_t frame_banks[FRAME_BANK_COUNT][WORK_WIDTH * WORK_HEIGHT],
                         unsigned older_frame_bank, unsigned newer_frame_bank,
                         gray_t reference_block[BLOCK_SIZE][BLOCK_SIZE],
                         gray_t search_window[SEARCH_SIZE][SEARCH_SIZE],
                         LoadRequest &request, bool restart, bool enable)
{
#pragma HLS INLINE // Put this helper inside the calling hardware block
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

// Tell load_windows() which pixel to fetch next, then advance to the next position
static void request_window_pixel(MatcherState &state, LoadRequest &request)
{
#pragma HLS INLINE // Put this helper inside the calling hardware block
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
#pragma HLS INLINE // Put this helper inside the calling hardware block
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

static bool confident_match(const MatcherState &state, const MatchSettings &settings)
{
#pragma HLS INLINE // Put this helper inside the calling hardware block
    bool textured = int(state.max_pixel) - int(state.min_pixel) >= int(settings.min_contrast);
    // Radius zero has no runner-up, so it only passes when the uniqueness check is disabled
    bool distinct_match = settings.min_sad_gap == 0 ||
        (state.second_sad != NO_MATCH_SAD &&
         int(state.second_sad) - int(state.best_sad) >= int(settings.min_sad_gap));
    bool close_match = state.best_sad <= BLOCK_SIZE * BLOCK_SIZE * int(settings.max_mean_sad);
    // A stationary block can pass all three quality checks
    return textured && distinct_match && close_match;
}

// Do one step of the search each time a pixel arrives and matching is enabled
// Load the 8 x 8 reference block and 14 x 14 search window, then wait for the reads to finish
// Try each shift over eight rows, wait for the scores to finish, then save the winning vector
// After all blocks, save the two frame IDs and wait until the result writes have finished
// Return true when the whole map is ready, then wait for the next frame
static bool match_step(gray_t frame_banks[FRAME_BANK_COUNT][WORK_WIDTH * WORK_HEIGHT],
                       unsigned older_frame_bank, unsigned newer_frame_bank,
                       uint32_t snapshot[SNAPSHOT_WORDS], uint32_t frame_id,
                       const MatchSettings &settings, bool save_results, bool restart, bool enable)
{
#pragma HLS INLINE // Put this helper inside the calling hardware block
    static gray_t reference_block[BLOCK_SIZE][BLOCK_SIZE];
    static gray_t search_window[SEARCH_SIZE][SEARCH_SIZE];
#pragma HLS ARRAY_PARTITION variable=reference_block complete dim=0 // Split both array dimensions into registers so a whole row is readable at once
#pragma HLS ARRAY_PARTITION variable=search_window complete dim=0 // Split both array dimensions into registers so any search row is readable at once
#pragma HLS RESET variable=reference_block off // Skip clearing this window on reset, it gets fully loaded before use
#pragma HLS RESET variable=search_window off // Skip clearing this window on reset, it gets fully loaded before use
    // WAIT_LOAD prevents the search from reading these arrays before loading has finished
#pragma HLS DEPENDENCE variable=reference_block inter false // Allow calls to overlap, the wait above separates loading from searching
#pragma HLS DEPENDENCE variable=search_window inter false // Allow calls to overlap, the wait above separates loading from searching

    static MatcherState state = {};
    static LoadRequest request = {};
    static bool confident = false;
    // Keep a copy of the state from the start of this call
    // The decision below must use those values, even after the helper functions update state
    const MatcherState state_before_step = state;

    update_sad_pipeline(state, reference_block, search_window, settings, restart, enable);
    load_windows(state, frame_banks, older_frame_bank, newer_frame_bank,
                 reference_block, search_window, request, restart, enable);

    if (restart) {
        state.block_x = state.block_y = 0;
        begin_block(state);
        if (!enable) state.phase = IDLE;
        return false;
    }
    if (!enable) return false;

    bool finished = state_before_step.phase == PUBLISH_MAP &&
                    state_before_step.wait_count == PIPELINE_GUARD - 1;
    // Only one of these actions runs on each step
    switch (state_before_step.phase) {
    case WAIT_LOAD:
    case DRAIN: {
        // WAIT_LOAD gives the last pixels time to reach the block and search arrays
        // DRAIN gives the last score and confidence decision time to finish
        // Both wait for 12 matching steps before moving on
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
        ap_uint<32> record = 0;
        record.range(7, 0) = ap_int<8>(state_before_step.best_dx);
        record.range(15, 8) = ap_int<8>(state_before_step.best_dy);
        record[CONFIDENT_BIT] = confident;
        if (save_results) {
            int index = int(state.block_y) * BLOCK_COLS + int(state.block_x);
            snapshot[SNAPSHOT_HEADER_WORDS + index] = record;
        }
        if (state.block_x == BLOCK_COLS - 1) {
            state.block_x = 0;
            if (state.block_y == BLOCK_ROWS - 1) {
                state.phase = WRITE_OLDER_ID;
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
    case WRITE_OLDER_ID:
        if (save_results) snapshot[0] = frame_id - 2;
        state.phase = WRITE_NEWER_ID;
        break;
    case WRITE_NEWER_ID:
        if (save_results) snapshot[1] = frame_id - 1;
        state.wait_count = 0;
        state.phase = PUBLISH_MAP;
        break;
    case PUBLISH_MAP:
        // Wait for all vector and frame-ID writes to finish before telling Python the results are ready
        if (state.wait_count == PIPELINE_GUARD - 1) {
            state.phase = IDLE;
        } else {
            ++state.wait_count;
        }
        break;
    case IDLE:
        break;
    }
    // Check confidence using the scores saved at the start of this call
    // WRITE_VECTOR uses this decision on a later call, so checking and saving happen separately
    // DRAIN leaves enough time for both, which helps the circuit meet its clock target
    confident = confident_match(state_before_step, settings);
    return finished;
}

void block_matching(pixel_stream &src, pixel_stream &dst,
                    uint32_t control, uint32_t request_id, uint32_t &completed_id,
                    uint32_t snapshot[SNAPSHOT_WORDS], uint32_t config_word)
{
#pragma HLS INTERFACE mode=axis port=src // Receive pixel packets, transfer only when both sides are ready
#pragma HLS INTERFACE mode=axis port=dst // Send the original pixel packets to the next block in the video path
#pragma HLS INTERFACE mode=s_axilite port=control bundle=control offset=0x10 // Python can enable matching or clear the saved frames
#pragma HLS INTERFACE mode=s_axilite port=request_id bundle=control offset=0x18 // Python writes a new nonzero ID to request results
#pragma HLS INTERFACE mode=s_axilite port=completed_id bundle=control offset=0x20 // Python reads the ID of the finished request
#pragma HLS INTERFACE mode=s_axilite port=config_word bundle=control offset=0x28 // Python sets confidence thresholds and search radius together
#pragma HLS INTERFACE mode=s_axilite port=snapshot bundle=control offset=0x1000 // Expose the saved result array for Python to read
#pragma HLS INTERFACE mode=ap_ctrl_none port=return // Run as pixels arrive, without a separate start command from Python
#pragma HLS PIPELINE II=1 style=flp // Aim for one pixel per clock and let started work finish when input pauses

    static gray_t frame_banks[FRAME_BANK_COUNT][WORK_WIDTH * WORK_HEIGHT];
#pragma HLS ARRAY_PARTITION variable=frame_banks complete dim=1 // Keep incoming and earlier frames in separate memories
#pragma HLS BIND_STORAGE variable=frame_banks type=ram_s2p impl=bram // Store each frame in block RAM with one read and one write port
#pragma HLS RESET variable=frame_banks off // Leave pixel memory alone on reset, track which frames are safe to use instead
#pragma HLS DEPENDENCE variable=frame_banks inter false // Allow overlap because capture writes and search reads use different frame memories

    // Each block loads 64 reference pixels and 196 search pixels, then compares 49 candidates with 8 rows each
    // Two 12-step guards and one vector write bring the total to 677 steps
    // 880 blocks plus two frame IDs and a final 12-step wait take 595774 steps
    // A frame provides 1280*720 - 1 = 921599 steps after its first pixel, so the work fits
    static ap_uint<11> pixel_x = 0; // Columns 0 to 1279 plus the out-of-range value 1280
    static ap_uint<10> pixel_y = 0; // Rows 0 to 719 plus the out-of-range value 720
    static ap_uint<2> capture_frame_bank = 0, history_frames = 0; // Both range from 0 to 2
    static bool frame_run = false, frame_geometry_ok = false, frame_complete = false;
    static uint32_t next_frame_id = 0, frame_id = 0;
    static uint32_t active_request = 0, published_id = 0;
    static bool saving = false;
    static MatchSettings settings = {};

    pixel_t pixel = src.read();
    // user marks the first pixel, also called SOF for start of frame
    if (pixel.user) {
        settings = decode_settings((control & CONTROL_CUSTOM_CONFIG) ? config_word : DEFAULT_CONFIG_WORD);
        bool run_requested = (control & CONTROL_RUN) && !(control & CONTROL_RESET);
        // Keep the previous frame only if it arrived completely while matching was enabled
        bool continuing = frame_geometry_ok && frame_complete && frame_run && run_requested;
        if (continuing) {
            capture_frame_bank = capture_frame_bank == FRAME_BANK_COUNT - 1 ? 0 : int(capture_frame_bank) + 1;
            if (history_frames < HISTORY_FRAME_COUNT) ++history_frames;
        } else {
            capture_frame_bank = history_frames = 0;
        }
        frame_id = next_frame_id++;
        frame_run = run_requested;
        pixel_x = pixel_y = 0;
        frame_geometry_ok = true;
        frame_complete = false;
    }

    // Reject unexpected dimensions or line endings so incomplete frames cannot enter the history
    bool inside_frame = pixel_x < FRAME_WIDTH && pixel_y < FRAME_HEIGHT;
    bool correct_line_end = bool(pixel.last) == (pixel_x == FRAME_WIDTH - 1);
    if (!inside_frame || !correct_line_end) frame_geometry_ok = false;
    bool matching_enabled = frame_run && frame_geometry_ok;

    if (matching_enabled && pixel_x % DOWNSAMPLE == 0 && pixel_y % DOWNSAMPLE == 0) {
        int index = (int(pixel_y) / DOWNSAMPLE) * WORK_WIDTH + int(pixel_x) / DOWNSAMPLE;
        frame_banks[int(capture_frame_bank)][index] = grayscale(pixel.data);
    }

    // Reuse frame memories in the order 0, 1, 2, then back to 0
    // For example, while writing memory 2, compare the older image in 0 with the newer image in 1
    unsigned older_frame_bank = capture_frame_bank == FRAME_BANK_COUNT - 1 ? 0 : unsigned(capture_frame_bank) + 1;
    unsigned newer_frame_bank = capture_frame_bank == 0 ? FRAME_BANK_COUNT - 1 : unsigned(capture_frame_bank) - 1;
    bool same_request = request_id == active_request;
    bool finished = match_step(frame_banks, older_frame_bank, newer_frame_bank, snapshot, frame_id,
                               settings, saving && same_request, bool(pixel.user),
                               matching_enabled && history_frames == HISTORY_FRAME_COUNT);

    // The first pixel resets the search, actual comparisons start on later pixels
    // Accept a request here so those later steps know whether to save their results
    // All values below are booleans, so & and | combine conditions without skipping any
    // This form helped HLS build faster control logic for the clock target
    bool accept = bool(pixel.user) & frame_run & bool(history_frames == HISTORY_FRAME_COUNT) &
                  (request_id != 0) & (request_id != published_id);
    bool continue_saving = !bool(pixel.user) & same_request & matching_enabled & saving;
    bool publish = continue_saving & finished;
    bool clear = accept | (bool(pixel.user) & !frame_run) | (request_id == 0);
    if (accept) active_request = request_id;
    if (publish) published_id = active_request;
    if (clear) published_id = 0;
    saving = accept | (continue_saving & !finished & (request_id != 0));
    completed_id = published_id;
    dst.write(pixel);

    if (pixel.last) {
        if (pixel_x == FRAME_WIDTH - 1 && pixel_y == FRAME_HEIGHT - 1) frame_complete = true;
        pixel_x = 0;
        if (pixel_y < FRAME_HEIGHT) ++pixel_y;
    } else if (pixel_x < FRAME_WIDTH) {
        ++pixel_x;
    }
}

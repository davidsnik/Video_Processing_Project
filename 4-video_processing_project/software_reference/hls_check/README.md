# hls_check

Runs the unchanged HLS function `block_matching()` in C simulation on a list of PNG frames, dumps every snapshot, and compares the vectors with `of_ref.py` (`rules="hls"`).

1. Copy `block_matching.cpp` and `block_matching.h` from `../../block_matching/` into this folder.
2. Copy `axipng.cpp/.h`, `spng.c/.h`, `miniz.c/.h` from the course streamulator into `sm/`.
3. Write `frames.lst`: one absolute path to a 1280×720 PNG per line (for example frames made by `gen_test.py`).
4. `vitis_hls -f run_csim.tcl` (tested with 2023.1; about 8 s per frame). Writes `hls_vectors.txt`.
5. `python compare_vectors.py frames.lst hls_vectors.txt --ref-rules`

Steps 4 and 5 use the hardware default settings. To test other settings (commit `417b049` and later), set two environment variables before step 4: `BM_CFG` = the config word in hex and `BM_OUT` = the output file, then give the same word to the comparison: `python compare_vectors.py frames.lst OUT --config HEX`. The word comes from `of_ref.pack_settings(min_contrast, min_gap, max_mean_sad, radius)`, for example `'%x' % pack_settings(8, 32, 30, 2)` gives `87802008`. With `BM_CFG` set, the testbench also sets `CONTROL_CUSTOM_CONFIG`.

`dump_tb.cpp` requests a new snapshot at the start of every frame k ≥ 2 (vectors for frames k−2 → k−1) and adds one extra copy of the last frame, so N frames give N−1 pairs.

## Register behaviour over time (`sim_matcher.py`)

Checks the Python emulator of the block's registers (`../sim_matcher.py`) against the same HLS function.

1. Same files as above: `block_matching.cpp/.h`, `sm/`, `frames.lst`.
2. `vitis_hls -f run_trace.tcl` (about 4 minutes for the 24 frames of `trace_script.txt`). Writes `hls_trace.txt`.
3. `python compare_trace.py frames.lst trace_script.txt hls_trace.txt`

`trace_tb.cpp` calls `block_matching()` once per pixel, so the script can change `request_id` before a given pixel and record `completed_id` and the 882 snapshot words after a given pixel. The script format is described at the top of `trace_tb.cpp`. `compare_trace.py` runs the same script on `SimMatcher` with its manual clock and compares every checkpoint. Result for commit `417b049`: `../results/sim_matcher_trace_417b049.txt` (86 checkpoints, all equal).

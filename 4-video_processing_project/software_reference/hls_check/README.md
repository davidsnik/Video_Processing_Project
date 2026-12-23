# hls_check

Runs the unchanged HLS function `block_matching()` in C simulation on a list of PNG frames, dumps every snapshot, and compares the vectors with `of_ref.py` (`rules="hls"`).

1. Copy `block_matching.cpp` and `block_matching.h` from `../../block_matching/` into this folder.
2. Copy `axipng.cpp/.h`, `spng.c/.h`, `miniz.c/.h` from the course streamulator into `sm/`.
3. Write `frames.lst`: one absolute path to a 1280×720 PNG per line (for example frames made by `gen_test.py`).
4. `vitis_hls -f run_csim.tcl` (tested with 2023.1; about 8 s per frame). Writes `hls_vectors.txt`.
5. `python compare_vectors.py frames.lst hls_vectors.txt --ref-rules`

Steps 4 and 5 use the hardware default settings. To test other settings (commit `417b049` and later), set two environment variables before step 4: `BM_CFG` = the config word in hex and `BM_OUT` = the output file, then give the same word to the comparison: `python compare_vectors.py frames.lst OUT --config HEX`. The word comes from `of_ref.pack_settings(min_contrast, min_gap, max_mean_sad, radius)`, for example `'%x' % pack_settings(8, 32, 30, 2)` gives `87802008`. With `BM_CFG` set, the testbench also sets `CONTROL_CUSTOM_CONFIG`.

`dump_tb.cpp` requests a new snapshot at the start of every frame k ≥ 2 (vectors for frames k−2 → k−1) and adds one extra copy of the last frame, so N frames give N−1 pairs.

# C simulation of block_matching() on a list of PNG frames, dumping every snapshot.
# Run from this folder with Vitis HLS 2023.1:  vitis_hls -f run_csim.tcl
# Before running: copy block_matching.cpp/.h from ../../block_matching into this folder, and
# axipng.*, spng.*, miniz.* from the course streamulator into ./sm/.
# frames.lst has one absolute PNG path per line.
# Optional environment variables:
#   BM_OUT  output file (default hls_vectors.txt)
#   BM_CFG  config_word in hex, e.g. 87802008; sets CONTROL_CUSTOM_CONFIG. Unset = hardware defaults.
set LIST [file normalize frames.lst]
set OUT  [file normalize [expr {[info exists ::env(BM_OUT)] ? $::env(BM_OUT) : "hls_vectors.txt"}]]
set CFG  [expr {[info exists ::env(BM_CFG)] ? $::env(BM_CFG) : ""}]
open_project -reset vec_prj
set_top block_matching
add_files block_matching.cpp
add_files -tb dump_tb.cpp
add_files -tb [glob sm/*]
open_solution -reset solution1 -flow_target vivado
set_part xc7z020clg400-1
create_clock -period 7 -name default
csim_design -O -argv "$LIST $OUT $CFG"
exit

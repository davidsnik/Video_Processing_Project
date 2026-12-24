# C simulation of block_matching() driven by a register script (see trace_tb.cpp).
# Run from this folder with Vitis HLS 2023.1:  vitis_hls -f run_trace.tcl
# Needs the same files as run_csim.tcl: block_matching.cpp/.h, sm/, frames.lst.
set LIST   [file normalize frames.lst]
set SCRIPT [file normalize trace_script.txt]
set OUT    [file normalize hls_trace.txt]
open_project -reset trace_prj
set_top block_matching
add_files block_matching.cpp
add_files -tb trace_tb.cpp
add_files -tb [glob sm/*]
open_solution -reset solution1 -flow_target vivado
set_part xc7z020clg400-1
create_clock -period 7 -name default
csim_design -O -argv "$LIST $SCRIPT $OUT"
exit

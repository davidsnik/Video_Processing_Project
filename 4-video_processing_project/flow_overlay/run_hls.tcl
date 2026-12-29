# C simulation, synthesis and IP export with Vitis HLS 2023.1:  vitis_hls -f run_hls.tcl
# Result: build/hls/solution1/impl/ip (IP for Vivado) and build/hls/solution1/syn/report
set here [file dirname [file normalize [info script]]]
file mkdir $here/build
cd $here/build
open_project -reset hls
set_top flow_overlay
add_files $here/flow_overlay.cpp
add_files -tb $here/flow_overlay_tb.cpp
open_solution -reset solution1 -flow_target vivado
set_part xc7z020clg400-1
create_clock -period 7 -name default
config_rtl -reset state
csim_design -O
csynth_design
export_design -format ip_catalog -vendor xilinx.com -library hls -version 1.0
exit

# Reuse the supplied base design and its course-specific peripheral cleanup
set project [file dirname [file normalize [info script]]]
set course [file normalize $project/../../0-provided_files/PYNQ-Z2/overlay/boards]
set build $project/build
file mkdir $build/vivado
cd $build
set_param general.maxThreads 4
proc read_text {path} { set f [open $path]; set text [read $f]; close $f; return $text }
set repos [list $course/ip]
foreach name {color_convert pixel_pack pixel_unpack trace_cntrl_32 trace_cntrl_64} {
    lappend repos $build/course_ip/$name/build/hls/impl/ip
}
lappend repos $build/hls/hls/impl/ip
create_project base $build/vivado/base -part xc7z020clg400-1 -force
set_property ip_repo_paths $repos [current_project]
update_ip_catalog
set script [read_text $course/Pynq-Z2/base/base.tcl]
set script [string map [list {${overlay_name}} base] $script]
set script [string map {xilinx.com:hls:trace_cntrl_32:1.4 xilinx.com:hls:trace_cntrl_32:1.0 xilinx.com:hls:trace_cntrl_64:1.4 xilinx.com:hls:trace_cntrl_64:1.0} $script]
regsub {set scripts_vivado_version [^\n]+} $script {set scripts_vivado_version [version -short]} script
regsub {set_property  ip_repo_paths  ../../ip \[current_project\]} $script {# Repositories configured by the outer build script.} script
foreach vlnv [lsort -unique [regexp -all -inline {xilinx.com:ip:[a-zA-Z0-9_]+:[0-9.]+} $script]] {
    if {[llength [get_ipdefs -all -quiet $vlnv]] == 0} {
        set family [join [lrange [split $vlnv :] 0 2] :]
        set available [lsort -dictionary [get_ipdefs -all -quiet ${family}:*]]
        if {[llength $available] == 0} { error "Missing required IP $vlnv" }
        set replacement [lindex $available end]
        puts "Updating $vlnv to $replacement"
        set script [string map [list $vlnv $replacement] $script]
    }
}
eval $script
if {[llength [get_bd_cells -quiet ps7_0]] == 0} {error "Course base design was not created"}
set cleanup [read_text $course/Pynq-Z2/base/run.tcl]
eval [string range $cleanup [string first {# Arduino} $cleanup] [expr {[string first {# Make wrapper} $cleanup] - 1}]]
# The supplied receiver uses range 1 (120-240 MHz). 720p60 needs range 2:
# 74.25 MHz * 10 / 2 = 371.25 MHz serial clock, with a legal 742.5 MHz VCO
set_property CONFIG.kClkRange 2 [get_bd_cells video/hdmi_in/frontend/dvi2rgb_0]
# This clock is already driven by PS FCLK0, not an external input pin
set_property CONFIG.PRIM_SOURCE No_buffer [get_bd_cells clk_wiz_10MHz]

# Insert the accelerator before the video DMA, TLAST continues to mean EOL
create_bd_cell -type ip -vlnv xilinx.com:hls:block_matching:1.0 video/block_matching_0
set input_pin [get_bd_intf_pins video/axi_vdma/S_AXIS_S2MM]
disconnect_bd_intf_net [get_bd_intf_nets -of_objects $input_pin] $input_pin
connect_bd_intf_net [get_bd_intf_pins video/hdmi_in/out_stream] [get_bd_intf_pins video/block_matching_0/src]
connect_bd_intf_net [get_bd_intf_pins video/block_matching_0/dst] $input_pin

# M00 to M09 belong to the supplied video design, M10 carries our controls and snapshot RAM
# The snapshot is inside the HLS AXI-Lite slave, so it needs no separate DMA or memory connection
set_property CONFIG.NUM_MI 11 [get_bd_cells video/axi_interconnect_0]
connect_bd_intf_net [get_bd_intf_pins video/axi_interconnect_0/M10_AXI] [get_bd_intf_pins video/block_matching_0/s_axi_control]
connect_bd_net [get_bd_pins video/clk_142M] [get_bd_pins video/block_matching_0/ap_clk] [get_bd_pins video/axi_interconnect_0/M10_ACLK]
connect_bd_net [get_bd_pins video/periph_resetn_clk142M] [get_bd_pins video/block_matching_0/ap_rst_n] [get_bd_pins video/axi_interconnect_0/M10_ARESETN]
assign_bd_address -offset 0x43C80000 -range 0x10000 -target_address_space [get_bd_addr_spaces ps7_0/Data] [get_bd_addr_segs video/block_matching_0/s_axi_control/Reg]
validate_bd_design
save_bd_design
add_files -norecurse [make_wrapper -files [get_files base.bd] -top]
set_property top base_wrapper [current_fileset]
# Keep the course's pin assignments, but constrain our actual HDMI input rate
set xdc [read_text $course/Pynq-Z2/base/vivado/constraints/base.xdc]
set xdc [string map [list {8.334 -waveform {0.000 4.167}} {13.468013 -waveform {0.000 6.7340065}}] $xdc]
# run.tcl removes these connectors, retain only constraints for surviving ports
set retained {}
foreach line [split $xdc "\n"] {
    if {![regexp {get_ports.*(pmoda_|pmodb_|arduino_|rpi_gpio_|Vaux)} $line]} {
        lappend retained $line
    }
}
set xdc [join $retained "\n"]
set f [open $build/video_720p.xdc w]
puts $f $xdc
close $f
add_files -fileset constrs_1 $build/video_720p.xdc
generate_target all [get_files base.bd]
# Serial and pixel clocks both originate in axi_dynclk's MMCM, so Vivado can
# derive their relationship through BUFIO/BUFR
# This legacy scoped XDC instead
# invents a path from the divided pixel clock back to the serial clock
set legacy_clock [get_files -all -quiet *rgb2dvi_clocks.xdc]
if {[llength $legacy_clock] != 1} {error "Cannot identify legacy output-clock constraint"}
set_property USED_IN_SYNTHESIS false $legacy_clock
set_property USED_IN_IMPLEMENTATION false $legacy_clock
update_compile_order -fileset sources_1
launch_runs synth_1 -jobs 4
wait_on_run synth_1
if {[get_property PROGRESS [get_runs synth_1]] ne "100%"} {error "Synthesis failed"}
open_run synth_1
report_utilization -file $build/utilization_synth.rpt
close_design
launch_runs impl_1 -to_step route_design -jobs 4
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {error "Implementation failed"}
open_run impl_1
report_utilization -file $build/utilization.rpt
report_utilization -hierarchical -file $build/utilization_hierarchy.rpt
report_timing_summary -report_unconstrained -file $build/timing.rpt
check_timing -verbose -file $build/timing_checks.rpt
report_bus_skew -file $build/bus_skew.rpt
report_methodology -file $build/methodology.rpt
report_cdc -details -file $build/cdc.rpt
report_drc -file $build/drc.rpt
foreach delay {max min} {
    set path [get_timing_paths -delay_type $delay -max_paths 1]
    if {[llength $path] == 0 || [get_property SLACK $path] < 0} {
        error "Timing failed ($delay); inspect build/timing.rpt"
    }
}
close_design
launch_runs impl_1 -to_step write_bitstream -jobs 4
wait_on_run impl_1
if {[get_property PROGRESS [get_runs impl_1]] ne "100%"} {error "Bitstream generation failed"}
file copy -force $build/vivado/base/base.runs/impl_1/base_wrapper.bit $build/block_matching.bit
file copy -force $build/vivado/base/base.gen/sources_1/bd/base/hw_handoff/base.hwh $build/block_matching.hwh
puts "Overlay ready: $build/block_matching.bit and block_matching.hwh"
close_project

# Puts flow_overlay between the frame buffers (axi_vdma) and the HDMI output of the PYNQ-Z2 base design.
# Use it while the block design "base" is open, before validate_bd_design:
#
#   set_property ip_repo_paths [concat [get_property ip_repo_paths [current_project]] <folder of the exported IP>] [current_project]
#   update_ip_catalog
#   source <repository>/4-video_processing_project/flow_overlay/insert_overlay.tcl
#
# It adds one port to the video interconnect and takes any free address, so it works with and without
# block_matching_0 (both tried with Vivado 2023.1). In Python the block is overlay.video.flow_overlay_0.
set overlay_cell [create_bd_cell -type ip -vlnv xilinx.com:hls:flow_overlay:1.0 video/flow_overlay_0]

# Video: axi_vdma -> flow_overlay -> hdmi_out
set frames_out [get_bd_intf_pins video/axi_vdma/M_AXIS_MM2S]
delete_bd_objs [get_bd_intf_nets -of_objects $frames_out]
connect_bd_intf_net $frames_out [get_bd_intf_pins $overlay_cell/src]
connect_bd_intf_net [get_bd_intf_pins $overlay_cell/dst] [get_bd_intf_pins video/hdmi_out/in_stream]

# Registers and maps
set overlay_bus [get_bd_cells video/axi_interconnect_0]
set overlay_port [get_property CONFIG.NUM_MI $overlay_bus]
set_property CONFIG.NUM_MI [expr {$overlay_port + 1}] $overlay_bus
set overlay_port [format "M%02d" $overlay_port]
connect_bd_intf_net [get_bd_intf_pins $overlay_bus/${overlay_port}_AXI] [get_bd_intf_pins $overlay_cell/s_axi_control]
connect_bd_net [get_bd_pins video/clk_142M] [get_bd_pins $overlay_cell/ap_clk] [get_bd_pins $overlay_bus/${overlay_port}_ACLK]
connect_bd_net [get_bd_pins video/periph_resetn_clk142M] [get_bd_pins $overlay_cell/ap_rst_n] [get_bd_pins $overlay_bus/${overlay_port}_ARESETN]
assign_bd_address [get_bd_addr_segs $overlay_cell/s_axi_control/Reg]

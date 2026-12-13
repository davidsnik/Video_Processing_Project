#!/bin/sh
# Vitis/Vivado 2026.1 must be on PATH (source their settings64.sh first).
set -eu
project=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
course="$project/../../0-provided_files/PYNQ-Z2/overlay/boards"
build="$project/build"
mkdir -p "$build"
cd "$project/block_matching"
# Keep the existing GUI component's configuration as the source of truth.
vitis-run --mode hls --csim --config block_matching_hls_config.cfg --work_dir "$build/hls"
v++ -c --mode hls --config block_matching_hls_config.cfg --work_dir "$build/hls"
vitis-run --mode hls --cosim --config block_matching_hls_config.cfg --work_dir "$build/hls"
vitis-run --mode hls --package --config block_matching_hls_config.cfg --work_dir "$build/hls"

# Rebuild the course's IP with the installed compiler; do not edit its sources.
# The two trace IPs are required while creating base.tcl, then removed by run.tcl.
for name in color_convert pixel_pack pixel_unpack trace_cntrl_32 trace_cntrl_64; do
    ip_dir="$build/course_ip/$name"
    mkdir -p "$ip_dir"
    cat > "$ip_dir/hls.cfg" <<CFG
part=xc7z020clg400-1
[hls]
syn.top=$name
syn.file=$course/ip/hls/$name/$name.cpp
clock=7ns
package.output.format=ip_catalog
package.output.syn=false
CFG
    v++ -c --mode hls --config "$ip_dir/hls.cfg" --work_dir "$ip_dir/build"
    vitis-run --mode hls --package --config "$ip_dir/hls.cfg" --work_dir "$ip_dir/build"
done
cd "$build"
vivado -mode batch -source "$project/build_overlay.tcl" -log overlay.log -journal overlay.jou

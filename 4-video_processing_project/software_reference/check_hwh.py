"""Can the PYNQ release on the board read our hardware handoff file? PC check, no board needed.

  python check_hwh.py HWH_PARSER_PY BLOCK_MATCHING_HWH

HWH_PARSER_PY is pynq/pl_server/hwh_parser.py of the PYNQ release on the board's SD card
(github.com/Xilinx/PYNQ, tag v2.5 for the board we used on 20 Nov; `pynq.__version__` on the
board gives the release). The file is run as it is; the two pynq modules it imports are
replaced by a few constants, so pynq does not have to be installed.

The script lists what the parser finds in the video part of the design and checks the things
our notebooks rely on:
  - video/block_matching_0 with the register offsets used in live_view.py and of_ref.py
  - video/axi_vdma with both interrupts (readframe() and writeframe() wait for them)
  - the hierarchies video/hdmi_in and video/hdmi_out with the IP the PYNQ video drivers look for
  - colour converter and pixel packer registers where the PYNQ v2.5 drivers write them
  - if the design has it: video/flow_overlay_0 with the offsets used in flow_overlay.py

It does NOT show that the bitstream loads or that video passes: that needs the board.
"""
import importlib.util
import sys
import types

import flow_overlay as fo
import live_view as lv

EXPECTED_REGISTERS = {"control": lv.CONTROL_OFFSET, "request_id": lv.REQUEST_OFFSET,
                      "completed_id": lv.COMPLETED_OFFSET, "config_word": lv.CONFIG_OFFSET,
                      "Memory_snapshot": lv.SNAPSHOT_OFFSET}
OVERLAY_REGISTERS = {"control": fo.CONTROL_OFFSET, "status": fo.STATUS_OFFSET, "Memory_arrows": fo.MAPS_OFFSET}
NEEDED_IP = ["video/axi_vdma", "video/block_matching_0", "video/hdmi_in/color_convert", "video/hdmi_in/pixel_pack",
             "video/hdmi_in/frontend/vtc_in", "video/hdmi_in/frontend/axi_gpio_hdmiin",
             "video/hdmi_out/color_convert", "video/hdmi_out/pixel_unpack", "video/hdmi_out/frontend/vtc_out",
             "video/hdmi_out/frontend/axi_dynclk"]
NEEDED_HIERARCHIES = ["video", "video/hdmi_in", "video/hdmi_in/frontend", "video/hdmi_out", "video/hdmi_out/frontend"]


def load_parser(parser_file):
    """Runs hwh_parser.py with stand-ins for pynq.ps and pynq.xlnk (a Zynq-7000 board)."""
    pynq = types.ModuleType("pynq")
    ps = types.ModuleType("pynq.ps")
    ps.ZYNQ_ARCH, ps.ZU_ARCH, ps.CPU_ARCH, ps.CPU_ARCH_IS_SUPPORTED = "armv7l", "aarch64", "armv7l", True
    xlnk = types.ModuleType("pynq.xlnk")
    xlnk.Xlnk = type("Xlnk", (), {"cma_mem_size": staticmethod(lambda _: 0)})
    pynq.ps, pynq.xlnk = ps, xlnk
    sys.modules.update({"pynq": pynq, "pynq.ps": ps, "pynq.xlnk": xlnk})
    spec = importlib.util.spec_from_file_location("board_hwh_parser", parser_file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def offsets(ip):
    # the 2026.1 tools call the register "control_r", the 2023.1 tools "control"
    return dict(("control" if name == "control_r" else name, reg["address_offset"])
                for name, reg in ip.get("registers", {}).items())


def check(parser_file, hwh_file):
    """Returns the list of problems; prints what was found."""
    parsed = load_parser(parser_file)._HWHZynq(hwh_file)
    ips, problems = parsed.ip_dict, []
    for name in sorted(ips):
        if name.startswith("video"):
            ip = ips[name]
            print("  %-42s %-40s 0x%08X  interrupts: %s"
                  % (name, ip.get("type"), ip.get("phys_addr", 0), ", ".join(sorted(ip.get("interrupts", {}))) or "-"))
    for name in NEEDED_IP:
        if name not in ips:
            problems.append("IP not found: " + name)
    for name in NEEDED_HIERARCHIES:
        if name not in parsed.hierarchy_dict:
            problems.append("hierarchy not found: " + name)
    if problems:
        return problems

    matcher = ips["video/block_matching_0"]
    found = offsets(matcher)
    print("block_matching_0 registers:", ", ".join("%s 0x%X" % kv for kv in sorted(found.items(), key=lambda kv: kv[1])))
    for name, offset in EXPECTED_REGISTERS.items():
        if found.get(name) != offset:
            problems.append("register %s: expected offset 0x%X, the file says %s" % (name, offset, found.get(name)))
    if matcher.get("addr_range", 0) < lv.SNAPSHOT_OFFSET + 4 * lv.SNAPSHOT_WORDS:
        problems.append("address range of block_matching_0 does not cover the snapshot memory")
    if "video/flow_overlay_0" in ips:
        found = offsets(ips["video/flow_overlay_0"])
        print("flow_overlay_0 registers:", ", ".join("%s 0x%X" % kv for kv in sorted(found.items(), key=lambda kv: kv[1])))
        for name, offset in OVERLAY_REGISTERS.items():
            if found.get(name) != offset:
                problems.append("flow_overlay_0, %s: expected offset 0x%X, the file says %s" % (name, offset, found.get(name)))
        if ips["video/flow_overlay_0"].get("addr_range", 0) < fo.MAPS_OFFSET + 8 * fo.MAP_WORDS:
            problems.append("address range of flow_overlay_0 does not cover both maps")
    for pin in ("s2mm_introut", "mm2s_introut"):
        if "video/axi_vdma/" + pin not in parsed.interrupt_pins:
            problems.append("interrupt of the video DMA not connected: " + pin)
    stores = ips["video/axi_vdma"].get("parameters", {}).get("C_NUM_FSTORES")
    print("frame buffers of the video DMA (C_NUM_FSTORES):", stores)
    if stores != "4":
        problems.append("C_NUM_FSTORES is %s; PYNQ v2.5 always assumes 4, and sim_matcher.py models 4" % stores)
    for name in ("video/hdmi_in/color_convert", "video/hdmi_out/color_convert"):
        if sorted(offsets(ips[name]).values())[:9] != [0x10 + 8 * i for i in range(9)]:
            problems.append("%s: the nine coefficients are not at 0x10, 0x18, ... as the PYNQ driver assumes" % name)
    for name in ("video/hdmi_in/pixel_pack", "video/hdmi_out/pixel_unpack"):
        if offsets(ips[name]).get("mode") != 0x10:
            problems.append("%s: register mode is not at 0x10 as the PYNQ driver assumes" % name)
    return problems


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    problems = check(sys.argv[1], sys.argv[2])
    for p in problems:
        print("PROBLEM:", p)
    print("RESULT: %s" % ("%d problem(s)" % len(problems) if problems else "the parser finds everything the notebooks use"))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()

# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Exercise the actual shared Tcl with recording stubs and check local board XML."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "pynq"))
from hardware_info import PARTS


def check(board):
    # tclsh (no Vivado) runs the preset and common design, including address/clock guards.
    with tempfile.TemporaryDirectory(dir=os.environ["FPGA_HW"]) as scratch:
        script = Path(scratch) / "test.tcl"
        script.write_text(r"""
set hw [file dirname [info script]]
file mkdir $hw/config
file copy $::env(FPGA_HW)/config/map.tcl $hw/config/
set ::env(FPGA_HW) $hw
set ::env(FPGA_XPR) $hw/test.xpr
set ::env(FPGA_HEADERS) ""
set ::env(FPGA_BOARD_DIR) [file normalize [lindex $argv 0]]
set ::env(BOARD_REPO) [file join $hw "custom boards"]
set argv {elaborate}
foreach file {kr260/hardware.tcl kr260/threads.tcl} {
    set f [open $file]
    if {![info complete [read $f]]} {error "Incomplete Tcl in $file"}
    close $f
}
array set params {board.repoPaths previous general.maxThreads 1 synth.maxThreads 1}
proc set_param {name value} {set ::params($name) $value}
proc get_param {name} {return $::params($name)}
proc open_project {path} {
    if {[get_param board.repoPaths] ne [list $::env(BOARD_REPO) previous]} {
        error "Board repository missing or split at project open"
    }
    foreach {key value} [concat $::preset_checks {DDRC__BUS_WIDTH {64 Bit}}] {
        set ::props(ps,CONFIG.PSU__$key) $value
    }
}
# Stop after project setup, before synth_design.
proc report_compile_order {args} {return -code return}
foreach command {add_files update_compile_order create_bd_design apply_bd_automation
                 validate_bd_design save_bd_design report_property generate_target} {
    proc $command {args} {}
}
foreach command {current_project get_filesets get_board_parts create_bd_cell get_bd_intf_pins
                 get_bd_pins get_bd_addr_segs get_bd_addr_spaces create_bd_addr_seg make_wrapper} {
    proc $command {args} {return [lindex $args end]}
}
proc get_files {args} {return {}}
proc set_property {flag value obj} {
    if {$flag eq "-dict"} {
        foreach {k v} $value {set ::props($obj,$k) $v}
    } else {set ::props($obj,$flag) $value}
}
proc get_property {key obj} {
    switch -- $key {
        PART {return $::part}
        CONFIG.C_EXT_RESET_HIGH {return 0}
        CONFIG.PSU__PSS_REF_CLK__FREQMHZ {return $::ref_mhz}
        CONFIG.PSU__CRL_APB__PL0_REF_CTRL__ACT_FREQMHZ {return $::FREQ_MHZ}
        RANGE {return $::PL_RANGE}
        OFFSET {return $::PL_BASE}
        default {return $::props($obj,$key)}
    }
}
proc connect_bd_intf_net {src dst} {set ::link($dst) $src}
proc connect_bd_net {src args} {foreach dst $args {set ::link($dst) $src}}
source kr260/hardware.tcl
foreach {dst src} {
    interconnect/S00_AXI ps/M_AXI_HPM0_FPD
    len5/S_AXI interconnect/M00_AXI
    len5/clk_i ps/pl_clk0
    ps/maxihpm0_fpd_aclk ps/pl_clk0
    reset/ext_reset_in ps/pl_resetn0
    len5/rst_ni reset/peripheral_aresetn
} {
    if {$link($dst) ne $src} {error "Bad PS connection $dst"}
}
foreach key {FREQ_MHZ IMEM_LATENCY DMEM_LATENCY IMEM_SIZE_BYTES DMEM_SIZE_BYTES} {
    if {$props(len5,CONFIG.$key) != [set $key]} {error "Bad runner parameter $key"}
}
puts "$board|$part|$ref_mhz"
foreach {k v} $preset_checks {puts "$k|$v"}
""")
        lines = subprocess.check_output(["tclsh", script, board], cwd=HERE, text=True).splitlines()
        lines = [line for line in lines if "|" in line]
        assert f"-period {1000 / int(os.environ['FREQ_MHZ']):.6f}" in (Path(scratch) / "config/clock.xdc").read_text()

    preset, part, ref = lines[0].split("|")
    _, name, _, version = preset.split(":")
    core = (HERE.parent / "len5_fpga.core").read_text().split(f"\n  {board}:\n")[1]
    assert part == PARTS[board] == re.search(r"part: (\S+)", core)[1]
    custom = os.getenv("BOARD_REPO")
    data = Path(os.environ["XILINX_VIVADO"]) / "data" if "XILINX_VIVADO" in os.environ else None
    if (custom and board == os.environ["BOARD"]) or (not custom and data):
        store = Path(custom) if custom else data / "xhub/boards/XilinxBoardStore/boards/Xilinx"
        folder = store / name / version
        xml = ET.parse(folder / "board.xml")
        assert xml.getroot().get("name") == name and xml.findtext("file_version") == version
        assert xml.find(".//component[@name='part0']").get("part_name") == part
        presets = [folder / "preset.xml"]
        if board == "kr260":
            presets.append(store / "kr260_carrier/2.0/preset.xml")
        params = {p.get("name"): p.get("value") for f in presets
                  for p in ET.parse(f).iter("user_parameter")}
        for item in lines[1:] + ["DDRC__BUS_WIDTH|64 Bit", "PSS_REF_CLK__FREQMHZ|" + ref]:
            k, v = item.split("|")
            assert params["CONFIG.PSU__" + k] == v, item
        print("Verified board preset", preset, folder)
    if data:
        ip = (data / "ip/xilinx/zynq_ultra_ps_e_v3_5/component.xml").read_text()
        for key in set(re.findall(r"CONFIG\.(PSU__\w+)", (HERE / "system.tcl").read_text())):
            assert f"<spirit:name>{key}</spirit:name>" in ip, key
    print("PASS block design Tcl, clock, reset, AXI, parameters and FuseSoC part", board, part)


for board in PARTS:
    check(board)

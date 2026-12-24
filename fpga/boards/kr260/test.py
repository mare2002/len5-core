"""Check XSA, BSP and A53 placement guards without a licensed device build."""
from pathlib import Path
import json
import os
import re
import runpy
import struct
import subprocess
import tempfile
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET
import zipfile

import software


def rejects(test, *args):
    try:
        test(*args)
    except ValueError:
        return
    raise AssertionError(f"{test.__name__} accepted invalid inputs")


def check_flow(d):
    root = Path(os.environ["FPGA_ROOT"])
    with patch.dict(os.environ, FPGA_HW=str(d)):
        flow = runpy.run_path(str(root / "scripts/hardware.py"))
    steps = [("synth_design", "system_wrapper.dcp"), ("route_design", "system_wrapper_routed.dcp")]
    job = flow["flow"] / "temp.runs" / "test"
    job.mkdir(parents=True)
    completed = []

    def execute(args, *, cwd, check):
        assert check
        if args[0] == "vivado":
            assert cwd == d and args[args.index("-tclargs") + 1:] == ["xsa", *sorted(completed)]
            if len(completed) < len(steps):
                (d / "pending-run").write_text(f"{job}\n{steps[len(completed)][0]}\n")
        else:
            assert args == ["bash", "runme.sh"] and cwd == job
            target, dcp = steps[len(completed)]
            (job / ".vivado.end.rst").touch()
            (job / dcp).write_bytes(b"checkpoint")
            completed.append(target)

    with patch.object(subprocess, "run", side_effect=execute):
        flow["build_runs"]("xsa")
        assert completed == ["synth_design", "route_design"]
    profile = d / "run.config"
    template = (root / "fpga.config").read_text()
    env = dict(os.environ, MAKEFLAGS="", GNUMAKEFLAGS="", MAKEOVERRIDES="")
    for suite, benchmark in (("all", "all"), ("coremark", "all"), ("all", "matmult-int")):
        values = dict(BOARD="kr260", CAPTURE="1", SUITE=suite, BENCHMARK=benchmark, CASE="all", REPEAT="0")
        text = template
        for key, value in values.items():
            text = re.sub(rf"^{key}\s*=.*$", f"{key}={value}", text, flags=re.M)
        profile.write_text(text)
        commands = subprocess.check_output(["make", "-n", "-C", str(root), "run", f"FPGA_CONFIG={profile}",
                                            f"LEN5_CONFIG={root / 'len5.config'}"], env=env, text=True)
        assert "hardware.py check-platform" in commands and "capture.sh launch" in commands
        assert not re.search(r"\b(vivado|fusesoc|program\.tcl|hardware\.py (?!check-platform))", commands)
    # Changes to the bundle are independent of the hardware, changes to the XSA are not.
    xsa = d / "test.xsa"
    xsa.write_bytes(b"original")
    flow["handoff"].write_text(json.dumps({str(xsa): flow["digest"](xsa)}))
    (d / "bundle.c").write_text("updated")
    flow["check"](False)
    xsa.write_bytes(b"stale")
    try:
        flow["check"](False)
    except SystemExit as exc:
        assert str(xsa) in str(exc)
    else:
        raise AssertionError("stale handoff was accepted")


def check_vitis(d):
    cmake = d / "cmake"
    cmake.write_text('#!/bin/sh\necho "$@"\n')
    cmake.chmod(0o755)
    with patch.dict(os.environ, PATH=str(d), VITIS_IDE_USER_TOOLCHAIN="/prior",
                    CUSTOM_TOOLCHAIN_PATH="/compiler"):
        software.limit_cmake(d)
        assert os.environ["CUSTOM_TOOLCHAIN_PATH"] == str(d / "tools") + os.pathsep + "/compiler"
        user = os.environ["VITIS_IDE_USER_TOOLCHAIN"]
        assert user.split(os.pathsep) == [str(d / "tools"), "/prior"]
        # Reproduce the server's PATH order with an argument recorder as AMD CMake.
        args = subprocess.check_output(["cmake", "--build", ".", "--parallel", "22", "--verbose"],
                                       env={"PATH": user + os.pathsep + str(d)}, text=True)
        assert args.strip() == "--build . --parallel 1 --verbose"

    with patch.object(software.time, "sleep"):
        component = Mock()
        component.get_status.side_effect = ["BUILDING", "BUILT", "BUILT"]
        component.get_last_build_result.side_effect = [{}, {"success": True, "status": "SUCCESS"}]
        software.build_component(component)
        component.build.assert_called_once_with()
        for status in ("BUILDING", "BUILT", "FAILED"):
            component = Mock()
            component.get_status.return_value = status
            component.get_last_build_result.return_value = {"success": False, "status": "FAILED"}
            rejects(software.build_component, component)
    if "XILINX_VITIS" in os.environ:
        # Exercise the real launcher's PATH setup without starting a BSP build.
        empyro = d / "empyro"
        empyro.write_text("#!/bin/sh\ncommand -v cmake\n")
        empyro.chmod(0o755)
        with patch.dict(os.environ, LOCAL_EMPYRO_EXE=str(empyro)):
            software.limit_cmake(d)
            launcher = Path(os.environ["XILINX_VITIS"]) / "bin/empyro"
            output = subprocess.check_output([launcher], text=True)
            assert output.splitlines()[-1] == str(d / "tools/cmake")


def check_fixture(d):
    cfg = {"PL_BASE": 0xa4000000, "PL_RANGE": 0x400000, "FREQ_MHZ": 50}
    xsa = d / "len5.xsa"
    with zipfile.ZipFile(xsa, "w") as z:
        z.writestr("system_wrapper.bit", b"routed")
        z.writestr("system.hwh", """
<EDKSYSTEM><SYSTEMINFO DEVICE="xck26" PACKAGE="sfvc784" SPEEDGRADE="-2LV" BOARD="xilinx.com:kr260_som:part0:2.0"/>
<MEMRANGE INSTANCE="len5" MASTERBUSINTERFACE="M_AXI_HPM0_FPD" BASEVALUE="0xa4000000" HIGHVALUE="0xa43fffff"/>
<MODULE MODTYPE="zynq_ultra_ps_e">
<PARAMETER NAME="PSU__MAXIGP0__DATA_WIDTH" VALUE="32"/>
<PARAMETER NAME="PSU__DDRC__BUS_WIDTH" VALUE="64 Bit"/>
<PARAMETER NAME="PSU__DDRC__SPEED_BIN" VALUE="DDR4_2400R"/>
<PARAMETER NAME="PSU__CRL_APB__PL0_REF_CTRL__ACT_FREQMHZ" VALUE="50.000000"/>
<PARAMETER NAME="PSU__UART1__PERIPHERAL__IO" VALUE="MIO 36 .. 37"/>
</MODULE></EDKSYSTEM>""")
    xsa.with_suffix(".bit").write_bytes(b"stale")
    rejects(software.check_xsa, xsa, cfg)
    xsa.with_suffix(".bit").write_bytes(b"routed")
    software.check_xsa(xsa, cfg)
    rejects(software.check_xsa, xsa, dict(cfg, PL_BASE=0))
    rejects(software.check_xsa, xsa, dict(cfg, FREQ_MHZ=100))
    (d / "xparameters.h").write_text("""
#define XPAR_LEN5_BASEADDR 0xa4000000
#define XPAR_LEN5_HIGHADDR 0xa43fffff
#define XPAR_PSU_DDR_0_S_AXI_BASEADDR 0x0
#define XPAR_PSU_DDR_0_S_AXI_HIGHADDR 0x7fffffff
""")
    (d / "bspconfig.h").write_text("#define STDOUT_BASEADDRESS 0xff010000U\n")
    software.check_bsp(d, cfg)
    rejects(software.check_bsp, d, dict(cfg, PL_RANGE=0x200000))
    export = d / "kr260/export/kr260"
    sw = export / "sw"
    for folder in ("boot", "qemu", "len5_standalone/build", "len5_standalone/lib"):
        (sw / folder).mkdir(parents=True)
    (export / "kr260.xpfm").touch()
    for sub in ("build", "lib"):
        (sw / "len5_standalone" / sub / "libxil.a").touch()
    (sw / "len5_standalone/include").symlink_to(d, target_is_directory=True)
    (sw / "boot/fsbl.elf").touch()
    (sw / "boot/pmufw.elf").write_bytes(b"board")
    (sw / "qemu/pmufw.elf").write_bytes(b"emulation")
    software.publish_platform(d, d, cfg, "digest", 49.9995)
    assert (d / "pmufw.elf").read_bytes() == b"board"
    (d / "bspconfig.h").write_text("#define STDOUT_BASEADDRESS 0xff000000\n")
    rejects(software.check_bsp, d, cfg)
    arm = d / "app.elf"
    link_map = d / "app.map"
    image = bytearray(120)
    image[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<HHIQQ", image, 16, 2, 183, 1, software.DDR, 64)
    struct.pack_into("<HH", image, 54, 56, 1)
    struct.pack_into("<IIQQQQQ", image, 64, 1, 5, 0, software.DDR, software.DDR, 120, 4096)
    arm.write_bytes(image)
    link_map.write_text("""
 0x01100000 _heap_start = .
 0x01200000 _heap_end = .
 0x01200000 _el3_stack_end = .
 0x01210000 __el3_stack = .
 0x01211000 _end = .
""")
    software.check_arm(arm, link_map)
    struct.pack_into("<Q", image, 64 + 24, 0xa4000000)
    arm.write_bytes(image)
    rejects(software.check_arm, arm, link_map)
    if "XILINX_VITIS" in os.environ:
        # Exercise the real toolchain/linker and map reader independently of a BSP.
        scripts = Path(os.environ["XILINX_VITIS"]) / "data/embeddedsw/scripts"
        # Compile against vendor declarations even if no XSA exists. These
        # stand-ins check C/ASM compatibility only, never enter the real build.
        bsp = scripts.parent / "lib/bsp"
        src = max(bsp.glob("standalone_v*"), key=lambda p: tuple(
            int(v) for v in p.name.split("_v")[1].split("_"))) / "src"
        app = Path(__file__).resolve().parents[2] / "arm"
        (d / "xparameters.h").write_text("#define XPAR_CPU_CORTEXA53_0_TIMESTAMP_CLK_FREQ 100000000U\n")
        (d / "bspconfig.h").write_text("#define STDOUT_BASEADDRESS 0xff010000U\n")
        paths = ("common", "common/gcc", "arm/common", "arm/common/gcc",
                 "arm/ARMv8/64bit", "arm/ARMv8/64bit/gcc")
        subprocess.run(["aarch64-none-elf-gcc", "-c", "-O2", "-mcpu=cortex-a53", "-DSDT",
                        "-Wall", "-Werror", "-I.", "-I", Path(os.environ["FPGA_HW"]) / "config",
                        *(f"-I{src / p}" for p in paths), app / "main.c", app / "runner.c"],
                       cwd=d, check=True)
        software.linker_script(scripts, d)
        subprocess.run(["aarch64-none-elf-gcc", "-mcpu=cortex-a53", "-nostdlib",
                        "-T", "lscript.ld", "-Wl,-Map=app.map", "-o", "app.elf", "-x", "c", "-"],
                       cwd=d, input=b"void _vector_table(void) {}\n", check=True)
        software.check_arm(arm, link_map)


def check_module():
    board = Path(__file__).resolve().parent
    hw = Path(os.environ["FPGA_HW"])
    for handoff in hw.glob("project/kr260-vivado/*.gen/sources_1/bd/system/hw_handoff/system.hwh"):
        cfg = {key: int(value) for key, value in re.findall(
            r"set (\w+) (\d+)", (hw / "config/map.tcl").read_text())}
        root = ET.parse(handoff)
        print("Verified Vivado block design, PL MHz", software.check_handoff([root], cfg))
        root.find(".//SYSTEMINFO").set("SPEEDGRADE", "-1")
        rejects(software.check_handoff, [root], cfg)
    sv = (board.parents[1] / "rtl/len5_fpga.sv").read_text().split(");")[0]
    shim = (board / "len5_bd.v").read_text()
    def signals(text):
        return re.findall(r"(input|output)\s+(?:wire|logic)\s+(\[\s*\d+:0\]\s+)?(\w+)",
                          re.sub(r"\s+", " ", text.replace("[ ", "[")))
    pins = signals(sv)
    assert pins == signals(shim) and len(pins) == 21
    for _, _, name in pins:
        assert re.search(rf"\.{name}\s*\({name}\)", shim)
    if "XILINX_VIVADO" in os.environ:
        data = Path(os.environ["XILINX_VIVADO"]) / "data"
        ip = data / "ip/xilinx/zynq_ultra_ps_e_v3_5/component.xml"
        props = set(re.findall(r'<spirit:name>(\w+)</spirit:name>', ip.read_text()))
        for key in re.findall(r'CONFIG\.(PSU__\w+)', (board / "board.tcl").read_text()):
            assert key in props, key
        parts = Path(os.getenv("BOARD_REPO") or data / "xhub/boards/XilinxBoardStore/boards/Xilinx")
        assert 'xck26-sfvc784-2LV-c' in (parts / 'kr260_som/2.0/board.xml').read_text()
        assert 'MIO 36 .. 37' in (parts / 'kr260_carrier/2.0/preset.xml').read_text()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=os.environ["FPGA_HW"]) as scratch:
        check_flow(Path(scratch))
        check_vitis(Path(scratch))
        check_fixture(Path(scratch))
    check_module()
    print("PASS KR260 map, BSP, ARM ELF/linker checks and module reference wiring")

"""Build one standalone Vitis A53 platform, then link a suite against its exported BSP."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

# This small subrange of the low PS DDR leaves the low 16 MiB alone.
DDR = 0x01000000
DDR_END = 0x05000000
STACK = 0x10000
HEAP = 0x100000
DOMAIN = "len5_standalone"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_xsa(xsa, cfg):
    with zipfile.ZipFile(xsa) as z:
        bit = one_file((f for f in z.namelist() if f.endswith(".bit")), "bitstream in XSA")
        require(z.read(bit) == xsa.with_suffix(".bit").read_bytes(), "XSA and programming bitstreams differ")
        handoffs = [ET.fromstring(z.read(f)) for f in z.namelist() if f.endswith(".hwh")]
    return check_handoff(handoffs, cfg)


def check_handoff(handoffs, cfg):
    require(any(h.get("DEVICE") == "xck26" and h.get("PACKAGE") == "sfvc784" and
                h.get("SPEEDGRADE") == "-2LV" and h.get("BOARD") == "xilinx.com:kr260_som:part0:2.0"
                for design in handoffs for h in design.iter("SYSTEMINFO")), "wrong KR260 board or part")
    ranges = [m for design in handoffs for m in design.iter("MEMRANGE")
              if m.get("INSTANCE", "").split("/")[-1] == "len5"]
    require(any(r.get("MASTERBUSINTERFACE") == "M_AXI_HPM0_FPD" and
                int(r.get("BASEVALUE"), 0) == cfg["PL_BASE"] and
                int(r.get("HIGHVALUE"), 0) == cfg["PL_BASE"] + cfg["PL_RANGE"] - 1
                for r in ranges), "XSA lacks LEN5 at the configured address and range")
    ps = next(m for h in handoffs for m in h.iter("MODULE") if m.get("MODTYPE") == "zynq_ultra_ps_e")
    params = {p.get("NAME"): p.get("VALUE") for p in ps.iter("PARAMETER")}
    freq = float(params["PSU__CRL_APB__PL0_REF_CTRL__ACT_FREQMHZ"])
    require(abs(freq - cfg["FREQ_MHZ"]) <= 0.001 * cfg["FREQ_MHZ"], "wrong PL clock")
    require(params["PSU__UART1__PERIPHERAL__IO"] == "MIO 36 .. 37", "wrong UART route")
    require(params["PSU__MAXIGP0__DATA_WIDTH"] == "32", "wrong PS loader width")
    require(params["PSU__DDRC__BUS_WIDTH"] == "64 Bit" and
            params["PSU__DDRC__SPEED_BIN"] == "DDR4_2400R", "wrong PS DDR preset")
    return freq


def check_bsp(inc, cfg):
    defs = {}
    for file in ("xparameters.h", "bspconfig.h"):
        for name, value in re.findall(r'^#define\s+(\w+)[ \t]+\(?(0[xX][\da-fA-F]+|\d+)',
                                      (inc / file).read_text(), re.M):
            defs[name] = int(value, 0)
    require(defs.get("STDOUT_BASEADDRESS") == 0xFF010000, "standalone stdout must use PS UART1")
    require(any("LEN5" in k and k.endswith("_BASEADDR") and value == cfg["PL_BASE"] and
                defs.get(k[:-8] + "HIGHADDR") == value + cfg["PL_RANGE"] - 1
                for k, value in defs.items()), "BSP AXI window mismatch")
    require(any("DDR" in k and "BASEADDR" in k and value <= DDR and
                defs.get(k.replace("BASEADDR", "HIGHADDR"), -1) >= DDR_END - 1
                for k, value in defs.items()), "ARM program outside BSP DDR aperture")


def one_file(files, name):
    matches = sorted(files)
    require(len(matches) == 1, f"Expected one {name}, got {matches}")
    return matches[0]


def limit_cmake(platform):
    os.environ.update(CMAKE_BUILD_PARALLEL_LEVEL="1", MAKEFLAGS="-j1")
    # The 2026.2 pyesw build_bsp.py/build_app.py explicitly pass --parallel 22.
    # Override that invocation for this client only, leaving the AMD install intact.
    cmake = shutil.which("cmake")
    require(cmake, "Expected cmake in the Vitis environment")
    wrapper = platform / "tools/cmake"
    wrapper.parent.mkdir(exist_ok=True)
    wrapper.write_text(f"""#!/bin/sh
if [ "$1 $2 $3" = '--build . --parallel' ]; then
    shift 4
    set -- --build . --parallel 1 "$@"
fi
exec {shlex.quote(cmake)} "$@"
""")
    wrapper.chmod(0o755)
    # Both vitis-server and its empyro child prepend their own CMake.
    # The latter reads CUSTOM_TOOLCHAIN_PATH after rebuilding PATH.
    for name in ("PATH", "VITIS_IDE_USER_TOOLCHAIN", "CUSTOM_TOOLCHAIN_PATH"):
        old = os.environ.get(name)
        os.environ[name] = str(wrapper.parent) + (os.pathsep + old if old else "")


def build_component(component):
    component.build()
    # Vitis 2026.2 publishes the status and result asynchronously after build().
    result = {}
    for _ in range(30):
        status = component.get_status()
        if status in ("BUILT", "FAILED"):
            result = component.get_last_build_result()
            if status == "FAILED" or result.get("status") == "FAILED":
                break
            if result.get("success") is True and result.get("status") == "SUCCESS":
                return
        time.sleep(1)
    raise ValueError(f"Vitis platform build did not succeed ({status}, {result})")


def build_platform(xsa, platform, cfg, digest, freq):
    platform.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(dir=platform, prefix="workspace-"))
    if hasattr(os, "sched_setaffinity"):
        os.sched_setaffinity(0, {min(os.sched_getaffinity(0))})
    limit_cmake(platform)
    import vitis
    client = vitis.create_client()
    try:
        client.set_workspace(str(workspace))
        component = client.create_platform_component(
            name="kr260", hw_design=str(xsa), cpu="psu_cortexa53_0", os="standalone",
            domain_name=DOMAIN, architecture="64-bit", fsbl_target="psu_cortexa53_0",
            is_pmufw_req=True)
        build_component(component)
    finally:
        vitis.dispose()
    publish_platform(workspace, platform, cfg, digest, freq)


def publish_platform(workspace, platform, cfg, digest, freq):
    export = workspace / "kr260/export/kr260"
    xpfm = one_file(export.glob("*.xpfm"), "exported Vitis platform")
    # The export also contains incremental build objects and QEMU boot images.
    bsp = export / "sw" / DOMAIN
    require((bsp / "lib/libxil.a").is_file(), "Missing exported standalone BSP library")
    check_bsp(bsp / "include", cfg)
    for name in ("fsbl.elf", "pmufw.elf"):
        shutil.copyfile(export / "sw/boot" / name, platform / name)
    info = dict(xsa=digest, xpfm=str(xpfm), bsp=str(bsp), actual_mhz=freq,
                cpu="psu_cortexa53_0", domain=DOMAIN)
    (platform / "ready.json").write_text(json.dumps(info, indent=2) + "\n")
    print(info)


def check_arm(elf, link_map):
    data = elf.read_bytes()
    require(data[:6] == b"\x7fELF\x02\x01" and struct.unpack_from("<HH", data, 16) == (2, 183),
            "expected an AArch64 little-endian executable")
    entry, phoff = struct.unpack_from("<QQ", data, 24)
    size, count = struct.unpack_from("<HH", data, 54)
    executable = False
    for n in range(count):
        kind, flags, _, vma, lma, _, length = struct.unpack_from("<IIQQQQQ", data, phoff + n * size)
        if kind != 1:
            continue
        require(vma == lma and DDR <= vma <= vma + length <= DDR_END, "PT_LOAD outside ARM DDR")
        executable |= bool(flags & 1 and vma <= entry < vma + length)
    require(executable, "invalid ARM entry")
    symbols = {name: int(addr, 16) for addr, name in re.findall(
        r'^\s*(0x[\da-fA-F]+)\s+(\w+)\s*=', link_map.read_text(), re.M)}
    require(DDR <= symbols["_heap_start"] < symbols["_heap_end"] <= symbols["_el3_stack_end"] <
            symbols["__el3_stack"] <= symbols["_end"] <= DDR_END, "invalid DDR stack/heap layout")
    require(symbols["_heap_end"] - symbols["_heap_start"] >= HEAP and
            symbols["__el3_stack"] - symbols["_el3_stack_end"] >= STACK, "ARM stack/heap too small")
    print(f"ARM entry {entry:#x}, DDR end {symbols['_end']:#x}, heap {HEAP}, EL3 stack {STACK}")


def linker_script(scripts, dest):
    ld = (scripts / "linker_files/lscript_a53.ld.in").read_text()
    for key, val in dict(CODE="ddr", DATA="ddr", STACK_SIZE=STACK, HEAP_SIZE=HEAP,
                         MEMORY_SECTION=f"MEMORY {{ ddr (rwx) : ORIGIN = {DDR:#x}, LENGTH = {DDR_END-DDR:#x} }}").items():
        ld = ld.replace(f"@{key}@", str(val))
    (dest / "lscript.ld").write_text(ld)


def build_arm(hw, platform, cfg, digest):
    info = json.loads((platform / "ready.json").read_text())
    require(info["xsa"] == digest and Path(info["xpfm"]).is_file(), "XSA changed, run make platform")
    bsp = Path(info["bsp"])
    check_bsp(bsp / "include", cfg)
    arm = Path(os.environ["FPGA_ROOT"]) / "arm"
    sw = Path(os.environ["FPGA_SW"])
    dest = sw / "arm"
    dest.mkdir(exist_ok=True)
    # Reuse AMD's A53 startup, linker template and compiler specs from the Vitis release.
    scripts = Path(os.environ["XILINX_VITIS"]) / "data/embeddedsw/scripts"
    linker_script(scripts, dest)
    subprocess.run(["aarch64-none-elf-gcc", "-O2", "-g", "-mcpu=cortex-a53", "-DSDT",
                    "-fno-tree-loop-distribute-patterns", f"-specs={scripts}/specs/arm/Xilinx.spec",
                    "-I", arm, "-I", hw / "config", "-I", bsp / "include", "-L", bsp / "lib",
                    "-T", "lscript.ld", "-Wl,-Map=len5.map", "-o", "checked.elf",
                    *sorted(arm.glob("*.c")), sw / "bundle.c",
                    "-Wl,--start-group,-lxilstandalone,-lxil,-lxiltimer,-lgcc,-lc,--end-group"],
                   cwd=dest, check=True)
    check_arm(dest / "checked.elf", dest / "len5.map")
    (dest / "checked.elf").replace(dest / "len5.elf")


def main(cmd):
    hw = Path(os.environ["FPGA_HW"])
    platform = hw / "platform"
    xsa = hw / "len5.xsa"
    require(xsa.is_file(), "No XSA. Run make bitstream xsa platform once for this configuration.")
    cfg = {key: int(value) for key, value in re.findall(
        r"set (\w+) (\d+)", (hw / "config/map.tcl").read_text())}
    digest = hashlib.sha256(xsa.read_bytes()).hexdigest()
    if cmd == "platform":
        build_platform(xsa, platform, cfg, digest, check_xsa(xsa, cfg))
    elif cmd == "arm":
        build_arm(hw, platform, cfg, digest)
    else:
        raise ValueError("expected platform or arm")


if __name__ == "__main__":
    main(sys.argv[1])

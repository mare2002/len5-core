"""Export the RTL constants and effective elaboration parameters to PS tools."""
import json
import os
import re
from pathlib import Path

if __package__:
    from .profiles import cpu_settings, sv_package
else:
    from profiles import cpu_settings, sv_package


def write_changed(path, text):
    if not path.exists() or path.read_text() != text:
        path.write_text(text)


def generate():
    root = Path(__file__).resolve().parents[1]
    if os.getenv('JOBS', '1') not in ('1', '2'):
        raise ValueError('Use JOBS=1 or 2')
    for key in ('FREQ_MHZ', 'IMEM_LATENCY', 'DMEM_LATENCY', 'IMEM_SIZE_BYTES', 'DMEM_SIZE_BYTES'):
        if not re.fullmatch('[1-9][0-9]*', os.environ[key]):
            raise ValueError(f'invalid {key}')
    dest = Path(os.environ['FPGA_HW']) / 'config'
    values, digest = cpu_settings(os.getenv("LEN5_CONFIG", root / "len5.config"))
    if os.getenv("LEN5_PROFILE", digest[:12]) != digest[:12]:
        raise ValueError("Processor configuration changed during Make, retry the command")
    dest.mkdir(parents=True, exist_ok=True)
    rtl = (root / 'rtl/runner_pkg.sv').read_text()
    params = {key: int(value.replace("'h", "0x"), 0) for key, value in re.findall(
        r"localparam int unsigned (\w+)\s*=\s*([\w']+);", rtl)}
    if len(params) != rtl.count("localparam"):
        raise ValueError("unsupported register map expression")
    params["LEN5_CONFIG_ID"] = int(digest[:8], 16)
    for key in ('FREQ_MHZ', 'IMEM_LATENCY', 'DMEM_LATENCY', 'IMEM_SIZE_BYTES', 'DMEM_SIZE_BYTES'):
        params[key] = int(os.environ[key])
    for port, limit in [('IMEM', 262144), ('DMEM', 1048576)]:
        size = params[port + '_SIZE_BYTES']
        if not (32768 <= size <= limit and not size & (size - 1)):
            raise ValueError(f'{port} requires a power of two in [32768, {limit}] bytes')
        if params[port + '_LATENCY'] not in (1, 2):
            raise ValueError(f'{port} latency must be 1 or 2')
    if not 1 <= params['FREQ_MHZ'] <= 250:
        raise ValueError('FREQ_MHZ must be in [1, 250]')
    tb = (root.parent / 'tb/packages/tb_config_pkg.sv').read_text()
    for key in ('IMEM_BASE_ADDR', 'DMEM_BASE_ADDR', 'SERIAL_ADDR', 'EXIT_ADDR'):
        literal = re.search(r"\b" + key + r":\s*64'h([\da-fA-F_]+)", tb)
        if not literal or int(literal[1], 16) != params[key]:
            raise ValueError(f'{key} disagrees with tb_config_pkg')
    # Feed the BSP's XSA clock or the PYNQ export clock into software only.
    platform = dest.parent / 'platform/ready.json'
    mhz = json.loads(platform.read_text())['actual_mhz'] if platform.exists() else params['FREQ_MHZ']
    hz = round(mhz * 1_000_000)
    if os.getenv("FPGA_BENCHMARK_HW"):
        path = Path(os.environ["FPGA_BENCHMARK_HW"])
        info = json.loads((path / "hardware.json" if path.is_dir() else path).read_text())
        exported = dict(info["config"])
        hz = exported.pop("PL_CLOCK_HZ")
        if info.get("schema") != 1 or exported != params or type(hz) is not int:
            raise ValueError("Benchmark configuration does not match the portable hardware map")
        mhz = hz / 1_000_000
    if abs(mhz - params['FREQ_MHZ']) > params['FREQ_MHZ'] * 0.001:
        raise ValueError('platform clock mismatch')
    write_changed(dest / 'len5_fpga_config_pkg.sv', sv_package(values))
    numeric = {key: int(literal.split("'h")[1], 16) for key, literal in values.items()}
    write_changed(dest / 'len5.json', json.dumps(numeric, indent=2) + "\n")
    write_changed(dest / 'runner_map.h', '#pragma once\n' +
                  ''.join(f'#define {k} {v}U\n' for k, v in params.items()) +
                  f'#define PL_CLOCK_HZ {hz}U\n')
    write_changed(dest / 'map.tcl', ''.join(f'set {k} {v}\n' for k, v in params.items()))


if __name__ == '__main__':
    generate()

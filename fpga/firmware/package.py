#!/usr/bin/env python3
"""Cross-build the LEN5 workload, validate ELF64 PT_LOADs and emit a standalone C bundle."""

import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
SW = HERE.parents[1] / "sw"
BENCH = SW / "benchmarks"
EM = BENCH / "embench"
CM = BENCH / "coremark/src/all"
TOOLS = os.getenv("RISCV_EXE_PREFIX", "riscv64-unknown-elf")
# The vendored Embench 1.0 baseline also includes minver, skipped by root make.
# Keep missing directories visible even if a partial checkout is supplied.
BASELINE = set("""aha-mont64 crc32 cubic edn huffbench matmult-int minver nbody
nettle-aes nettle-sha256 nsichneu picojpeg qrduino sglib-combined slre st statemate
ud wikisort""".split())
SEEDS = {"performance": (0, 0, 0x66), "validation": (0x3415, 0x3415, 0x66)}
BANKS = ("IMEM", "DMEM")
ELF = struct.Struct("<16sHHIQQQIHHHHHH")
PHDR = struct.Struct("<IIQQQQQQ")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def define(text, name):
    m = re.search(rf"^\s*#define\s+{name}\s+\(?(0[xX][a-fA-F0-9]+|[0-9]+)[uUlL]*\)?\s*$", text, re.M)
    require(m, f"missing_{name}")
    return int(m[1], 0)


def inventory(smoke):
    cases = []
    for mode, seeds in SEEDS.items():
        cases.append(dict(id="coremark/" + mode, suite="coremark", benchmark="coremark",
                          mode=("smoke-" if smoke else "") + mode, seeds=seeds,
                          iterations=int(smoke), algorithms=["list", "matrix", "state"],
                          timeout_ms=5000 if smoke else 120000, data_bytes=2000,
                          validation="seed+list+matrix+state CRCs", diagnostic=0, unsupported=""))
    dirs = {d.name for d in (EM / "src").glob("*") if d.is_dir() and not d.name.startswith(".")}
    for name in sorted(BASELINE | dirs):
        require(re.fullmatch("[a-z0-9-]+", name), "invalid_benchmark_name")
        case = dict(id="embench/" + name, suite="embench", benchmark=name,
                    mode="embench", diagnostic=0, timeout_ms=5000, iterations=0,
                    validation="verify_benchmark", unsupported="")
        if name == "minver":
            case["float_load"] = "lw + fmv.w.x (reserved t6)"
        try:
            source = "\n".join(p.read_text() for p in sorted((EM / "src" / name).glob("*.c")))
            require(source, "missing_source")
            require(re.search(r"\bverify_benchmark\s*\(", source), "missing_oracle")
            support = EM / "support"
            case["warmup"] = define((support / "support.h").read_text(), "WARMUP_HEAT")
            # CPU_MHZ in this port scales the workload. mcycle uses the PL clock.
            case["scale_factor"] = define(source, "LOCAL_SCALE_FACTOR")
            case["cpu_mhz_scale"] = define((support / "boardsupport.h").read_text(), "CPU_MHZ")
            case["iterations"] = case["scale_factor"] * case["cpu_mhz_scale"]
            require(case["iterations"] > 0, "empty_workload")
        except OSError:
            case["unsupported"] = "missing_support"
        except ValueError as error:
            case["unsupported"] = str(error)
        cases.append(case)
    return cases


def select(suite, benchmark, single, smoke, repeat):
    chosen = [c for c in inventory(smoke) if suite in ("all", c["suite"])
              and benchmark in ("all", c["benchmark"]) and single in ("all", c["id"])]
    require(chosen, "no_matching_case")
    if repeat:
        require((suite, benchmark, single) == ("all", "all", "all"), "REPEAT_requires_all")
        smoke_cases = {c["id"]: c for c in inventory(True)}
        for label, key in [("coremark-1", "coremark/performance"),
                           ("matmult-int", "embench/matmult-int"),
                           ("coremark-2", "coremark/performance")]:
            chosen.append(dict(smoke_cases[key], id="diag/" + label, diagnostic=1))
    return chosen


def build_image(case, directory, cfg_dir, cfg):
    name = case["benchmark"]
    directory.mkdir(parents=True, exist_ok=True)
    # Link to the physical bases. Leave room to measure and report overflows
    # before rejecting an image against the actual bank capacities below.
    imem, dmem = (cfg[b + "_BASE_ADDR"] for b in BANKS)
    (directory / "len5_memory_regions.ld").write_text(
        f"MEMORY {{\n  ROM (rx) : ORIGIN = {imem:#x}, LENGTH = {dmem-imem:#x}\n"
        f"  RAM (rw) : ORIGIN = {dmem:#x}, LENGTH = {cfg['SERIAL_ADDR']-dmem:#x}\n}}\n")
    device = SW / "device"
    sources = [device / f for f in ("crt/crt0.S", "crt/vectors.S", "base/memory.c",
                                    "runtime/len5.c", "runtime/syscall.c")]
    flags = ["-march=rv64imfd_zicsr", "-mabi=lp64d", "-mstrict-align", "-ffp-contract=off",
             "-O2", "-flto=1", "-ffunction-sections", "-fdata-sections", "-fno-builtin"]
    if name == "minver":
        # Only this workload needs single-precision loads. Keep both the
        # vendored C algorithm and its verification tolerances unchanged.
        flags += ["-ffixed-t6", "-Wa," + str(HERE / "minver.inc")]
    cmd = [TOOLS + "-gcc", *flags, "-Wall", "-nostartfiles", "-static", "-specs=nano.specs",
           "-I", cfg_dir, "-include", HERE / "io.h", "-I", device / "base",
           "-I", device / "runtime", "-Wl,-n,-L,.,--gc-sections,-Map,main.map",
           "-T", SW / "linker/len5-sim.ld", "-o", "main.elf"]
    if name == "coremark":
        sources += [CM / f"core_{part}.c" for part in ("main", "list_join", "matrix", "state", "util")]
        sources += [HERE / "core_portme.c"]
        cmd += ["-I", CM, "-include", HERE / "core_portme.h",
                '-DCOMPILER_FLAGS="' + ' '.join(flags) + '"', "-u", "_printf_float"]
    else:
        sources += sorted((EM / "src" / name).glob("*.c"))
        sources += [EM / "support/beebsc.c", EM / "support/support.c", HERE / "embench.c"]
        cmd += ["-I", EM / "support", "-DEMBENCH_REPETITIONS=%du" % case["iterations"]]
    cmd += [*sources, "-lm"]
    with (directory / "build.log").open("w") as log:
        print(" ".join(map(str, cmd)), file=log, flush=True)
        result = subprocess.run(cmd, cwd=directory, stdout=log, stderr=subprocess.STDOUT)
    require(not result.returncode, "compile_error")
    elf = directory / "main.elf"
    symbols = subprocess.check_output([TOOLS + "-nm", "--defined-only", elf], text=True)
    syms = {name: int(value, 16) for value, _, name in (s.split(None, 2) for s in symbols.splitlines())}
    readelf = subprocess.check_output([TOOLS + "-readelf", "-A", elf], text=True)
    arch = re.search(r'Tag_RISCV_arch:\s*"([^"]+)"', readelf)
    require(arch and re.fullmatch(r"rv64i[0-9p]*(_(m|f|d|zicsr|zmmul)[0-9p]*)*", arch[1]),
            "unsupported_isa")
    return elf.read_bytes(), syms


def parse_image(data, symbols, cfg):
    """PT_LOAD VMA is the native write destination. Preserve LMA independently."""
    require(len(data) >= ELF.size, "truncated_header")
    ident, typ, machine, ver, entry, phoff, _, flags, size, step, count, *_ = ELF.unpack_from(data)
    require(ident[:7] == b"\x7fELF\x02\x01\x01" and (typ, machine, ver, flags) == (2, 243, 1, 4),
            "expected_RV64_LE_LP64D_static_executable")
    require(entry == cfg["BOOT_PC"] and entry % 4 == 0, "wrong_entry")
    require(size == ELF.size and step == PHDR.size and phoff >= size and
            phoff + count * step <= len(data), "invalid_program_headers")
    bases = [cfg[b + "_BASE_ADDR"] for b in BANKS]
    code_end, data_end = bases
    records = []
    for i in range(count):
        typ, flags, off, vma, lma, fs, ms, align = PHDR.unpack_from(data, phoff + step * i)
        require(typ not in (2, 3, 7), "unsupported_dynamic_or_TLS")
        if typ != 1:
            continue
        require(fs <= ms and ms and off + fs <= len(data) and
                (not fs or off >= phoff + count * step), "invalid_load_size")
        require(align <= 1 or (align & (align - 1) == 0 and (off-vma) % align == 0), "invalid_alignment")
        require(flags in (4, 5, 6), "unsafe_segment_permissions")
        bank = 0 if flags == 5 else 1
        limit = bases[1] if not bank else min(cfg["SERIAL_ADDR"], cfg["EXIT_ADDR"])
        require(bases[bank] <= vma and vma + ms <= limit and lma + ms <= 2**32,
                "invalid_" + BANKS[bank] + "_range")
        if fs and lma != vma:
            require(any(cfg[b + "_BASE_ADDR"] <= lma and
                        lma + fs <= cfg[b + "_BASE_ADDR"] + cfg[b + "_SIZE_BYTES"]
                        for b in BANKS), "invalid_LMA")
        require(bank or (vma | fs | ms) % 4 == 0, "unaligned_IMEM")
        for _, start, _, _, length in records:
            require(vma + ms <= start or start + length <= vma, "overlapping_PT_LOAD")
        if bank:
            data_end = max(data_end, vma + ms)
        else:
            code_end = max(code_end, vma + ms)
        records.append((bank, vma, lma, data[off:off+fs], ms))
    require(any(b == 0 and a <= entry and entry + 4 <= a + len(d)
                for b, a, _, d, _ in records), "entry_not_file_backed")
    require(any(b == 0 and a == bases[0] and len(d) >= 256
                for b, a, _, d, _ in records), "missing_vectors")
    require(all(k in symbols for k in ("_sp", "__bss_start", "__bss_end", "__stack_size", "__heap_size")),
            "missing_linker_symbols")
    stack, heap = symbols["__stack_size"], symbols["__heap_size"]
    start, end = symbols["__bss_start"], symbols["__bss_end"]
    require(symbols["_sp"] == data_end and data_end % 16 == 0 and stack > 0 and heap > 0 and
            bases[1] <= start <= end <= data_end - stack - heap and
            any(b == 1 and a + len(d) <= start and a + ms == data_end
                for b, a, _, d, ms in records), "invalid_stack_heap_bss")
    usage = dict(imem=code_end-bases[0], dmem=data_end-bases[1], bss=end-start,
                 data=sum(len(d) for b, _, _, d, _ in records if b), stack=stack, heap=heap)
    return records, usage


def capacity_error(usage, cfg):
    failures = []
    for bank in BANKS:
        diff = usage[bank.lower()] - cfg[bank + "_SIZE_BYTES"]
        if diff > 0:
            failures.append(f"{bank}_short_{diff}_bytes")
    return "_and_".join(failures)


def inputs(records, address, case):
    """Use one shared ELF. Split the initialized data only around the seed array."""
    patch = struct.pack("<5I", *case["seeds"], case["iterations"], 0)
    result = []
    found = False
    for b, a, p, d, ms in records:
        start = address - a
        stop = start + len(patch)
        if b == 1 and 0 <= start and stop <= len(d):
            require(address % 4 == 0, "unaligned_input")
            if start:
                result.append((b, a, p, d[:start], start))
            result.append((b, address, p + start, patch, len(patch)))
            if ms > stop:
                result.append((b, a + stop, p + stop, d[stop:], ms - stop))
            found = True
        else:
            result.append((b, a, p, d, ms))
    require(found, "inputs_outside_dmem")
    return result


def package(cases, out, cfg_dir, cfg):
    images = {}
    payload = bytearray()
    offsets = {}
    segments = []
    for c in cases:
        name = c["benchmark"]
        c.update(entry=cfg["BOOT_PC"], sha256="-", crc32=0, stack=0, heap=0,
                 first_segment=len(segments), segment_count=0, segments=[])
        if not c["unsupported"] and name not in images:
            try:
                raw, symbols = build_image(c, out / "images" / name, cfg_dir, cfg)
                records, usage = parse_image(raw, symbols, cfg)
                images[name] = (records, usage, symbols.get("core_inputs"), capacity_error(usage, cfg))
            except (OSError, subprocess.CalledProcessError, ValueError) as e:
                reason = str(e) if isinstance(e, ValueError) else "toolchain_failure"
                print(f"{name}: {e}", file=sys.stderr)
                images[name] = ([], {}, None, reason)
        if not c["unsupported"]:
            records, usage, seed_addr, error = images[name]
            c.update(usage, unsupported=error)
        if c["unsupported"]:
            print(f"{c['id']} UNSUPPORTED {c['unsupported']}", file=sys.stderr)
            continue
        if "seeds" in c:
            try:
                require(seed_addr is not None, "missing_core_inputs")
                records = inputs(records, seed_addr, c)
            except ValueError as e:
                c["unsupported"] = str(e)
                print(f"{c['id']} UNSUPPORTED {e}", file=sys.stderr)
                continue
        data = b"".join(rec[3] for rec in records)
        c.update(sha256=hashlib.sha256(data).hexdigest(), crc32=zlib.crc32(data),
                 segment_count=len(records))
        for bank, addr, lma, blob, ms in records:
            if blob not in offsets:
                offsets[blob] = len(payload)
                payload.extend(blob)
            seg = dict(bank=bank, offset=addr - cfg[BANKS[bank] + "_BASE_ADDR"],
                       file_size=len(blob), mem_size=ms, payload_offset=offsets[blob], paddr=lma)
            c["segments"].append(seg)
            segments.append(seg)
        print(f"{c['id']} IMEM {c['imem']} DMEM {c['dmem']} (init {c['data']} BSS {c['bss']} "
              f"heap {c['heap']} stack {c['stack']}) {c['mode']}")
    return segments, bytes(payload)


def emit(out, cfg, cases, segments, payload):
    manifest = dict(config=cfg, cases=cases, case_count=len(cases), payload_size=len(payload),
                    payload_sha256=hashlib.sha256(payload).hexdigest(),
                    segment_count=len(segments), unsupported=[c["id"] for c in cases if c["unsupported"]])
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    (out / "payload.bin").write_bytes(payload)
    with (out / "bundle.c").open("w") as f:
        print('#include "bundle.h"', file=f)
        print('#include "runner_map.h"', file=f)
        for key, value in cfg.items():
            print(f'#if {key} != {value}U\n#error "stale firmware map: {key}"\n#endif', file=f)
        for key in ("case_count", "segment_count", "payload_size"):
            print(f"const uint32_t {key} = {manifest[key]};", file=f)
        print("const case_t cases[] = {", file=f)
        fields = ("id suite benchmark mode unsupported sha256 timeout_ms entry first_segment "
                  "segment_count iterations diagnostic crc32 stack heap").split()
        for c in cases:
            print("    {" + ", ".join(json.dumps(c[k]) for k in fields) + "},", file=f)
        print("};\nconst segment_t segments[] = {", file=f)
        if not segments:
            print("    {0, 0, 0, 0, 0, 0},", file=f)
        for s in segments:
            print("    {" + ", ".join(map(str, s.values())) + "},", file=f)
        print("};\nconst uint8_t payload[] = {", file=f)
        for pos in range(0, len(payload), 24):
            print("    " + "".join(f"0x{x:02x}," for x in payload[pos:pos+24]), file=f)
        if not payload:
            print("    0,", file=f)
        print("};", file=f)


def main():
    out = Path(os.environ["FPGA_SW"]).resolve()
    cfg_dir = Path(os.environ["FPGA_HW"]).resolve() / "config"
    # Synthesis experiments may disable facilities required by the benchmark ABI.
    cpu = json.loads((cfg_dir / "len5.json").read_text())
    for key, expected in dict(BOOT_VM_MODE=0, LEN5_M_EN=1, LEN5_DIV_EN=1, LEN5_F_EN=1,
                              LEN5_D_EN=1, ONLY_DOUBLEWORD_MEM_ACCESSES=0).items():
        if key in cpu:
            require(cpu[key] == expected,
                    f"RV64IMFD benchmark firmware requires {key}={expected} in the LEN5 profile")
    text = (cfg_dir / "runner_map.h").read_text()
    keys = ("IMEM_BASE_ADDR", "DMEM_BASE_ADDR", "IMEM_SIZE_BYTES", "DMEM_SIZE_BYTES",
            "SERIAL_ADDR", "EXIT_ADDR", "BOOT_PC", "FREQ_MHZ", "PL_CLOCK_HZ", "LOG_SIZE_BYTES",
            "IMEM_LATENCY", "DMEM_LATENCY", "RAM_IMPL", "LEN5_CONFIG_ID")
    cfg = {k: define(text, k) for k in keys}

    def enabled(key):
        value = os.getenv(key, "0")
        require(value in ("0", "1"), f"{key}_requires_0_or_1")
        return value == "1"

    cases = select(*(os.getenv(k) or "all" for k in ("SUITE", "BENCHMARK", "CASE")),
                   enabled("SMOKE"), enabled("REPEAT"))
    out.mkdir(parents=True, exist_ok=True)
    segments, payload = package(cases, out, cfg_dir, cfg)
    emit(out, cfg, cases, segments, payload)
    unsupported = sum(bool(c["unsupported"]) for c in cases)
    print(f"{len(cases)} planned, {unsupported} unsupported, {len(payload)} payload bytes")
    if unsupported:
        print("Incomplete bundle. Runnable cases remain enabled. See manifest.json and images/*/build.log.",
              file=sys.stderr)


if __name__ == "__main__":
    main()

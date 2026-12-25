#!/usr/bin/env python3
"""Audit the configured LEN5 hierarchy and block-specific generated logic."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[2]
# Count actual datapaths, including the floating-point implementation inside its wrapper.
CELLS = {
    "u_alu": "alu", "u_mult": "mult", "u_div": "div", "u_fpu": "fpnew_top",
    "u_branch_unit": "branch_unit", "u_load_store_unit": "load_store_unit",
    "u_load_buffer": "load_buffer", "u_store_buffer": "store_buffer",
    "u_cdb_arbiter": "cdb_arbiter", "u_cdb": "cdb", "u_rob": "rob", "u_commit_cu": "commit_cu",
    "u_commit_stage": "commit_stage", "u_blocks": "block_table",
    "u_physical_reg_file": "physical_reg_file", "u_physical_reg_status": "physical_reg_status",
    "u_rename_map": "rename_map", "u_branch_rs": "branch_rs", "u_arith_rs": "arith_rs",
    "u_mult_rs": "arith_rs", "u_div_rs": "arith_rs", "u_fpu_rs": "arith_rs_fpu",
}
DEPTHS = {
    "u_rob": 32, "u_branch_rs": 4, "u_arith_rs": 8, "u_mult_rs": 4, "u_div_rs": 4,
    "u_fpu_rs": 8, "u_load_buffer": 8, "u_store_buffer": 16,
}
# A named generate scope must exist only in configurations that use it.
SCOPES = {
    "commit_stage": "gen_blocks", "commit_cu": "gen_modes", "rob": "gen_sparse",
    "rename_map": "gen_blocks", "physical_reg_status": "gen_owner",
    "branch_training_queue": "gen_block", "store_buffer": "gen_block_pointers",
    "arith_rs": "gen_block_owner", "arith_rs_fpu": "gen_block_owner",
    "branch_rs": "gen_block_owner", "rs_alloc_fifo": "gen_block_owner",
}


def run(command, cwd, log):
    with log.open("w") as stream:
        stream.write(" ".join(command) + "\n")
        stream.flush()
        result = subprocess.run(command, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT, timeout=180)
    if result.returncode:
        raise SystemExit(f"FAIL {log}:\n" + "\n".join(log.read_text().splitlines()[-12:]))


STATIONS = ("STORE", "LOAD", "BR", "ALU", "MUL", "DIV", "FPU")
ARITH = ("u_arith_rs", "u_mult_rs", "u_div_rs", "u_fpu_rs")


def expected_rows(config):
    # Each byte is a station + 1 in its low three bits and a local port above.
    # Independently predict the default rows, then apply explicit test overrides.
    count = config.get("NUM_CDB", 1)
    if count == 1:
        rows = [[1, 2, 3, 4, 5, 6, 7]]
    elif count == 2:
        rows = [[4, 5, 6, 3], [2, 12, 1, 7]]
    else:
        rows = [[4, 5, 6], [2, 12], [3, 20, 1], [7, 28]] + [[4 + k * 8] for k in range(4, count)]
    for k, row in enumerate(rows):
        if f"CDB_ROW{k}" in config:
            rows[k] = [x for x in config[f"CDB_ROW{k}"].to_bytes(8, "little") if x]
        else:
            rows[k] = [x for x in row if x % 8 != 4 or x // 8 < config["ALU_NUM_UNITS"]]
    return rows


def number(node):
    return int(node.attrib["name"].split("'h")[1], 16)


def indexed(module, scope):
    return [n for n in module.findall("begin") if n.get("name", "").startswith(scope + "[")]


def direct_wire(assignment):
    # Verify both endpoints are constant part-selects, so this connection
    # cannot hide a run-time source selector or a variable return path.
    return endpoint(assignment[0]), endpoint(assignment[1])


def endpoint(node):
    if node.tag == "varref":
        return node.get("name"), 0
    offset = number(node.find("const"))
    width = int(node.attrib["widthConst"])
    if offset % width:
        raise ValueError(f"Misaligned connection at {node.get('loc')}")
    return node.find("varref").get("name"), offset // width


def check_channels(path, config, datapath, modules):
    rows = expected_rows(config)
    scopes = {"u_cdb": "gen_channel", "u_commit_stage": "gen_input", "u_rob": "gen_lookup",
              "u_physical_reg_status": "gen_write_ports"}
    channels = {name: indexed(datapath[name], scope) for name, scope in scopes.items()}
    if any(len(nodes) != len(rows) for nodes in channels.values()):
        raise RuntimeError(f"{path}: incomplete arbitration, capture, lookup or writeback")
    width = number(datapath["u_physical_reg_file"].find("var[@name='Width']/const"))
    if width != config["ISSUE_WIDTH"] or width < len(rows):
        raise RuntimeError(f"{path}: invalid PRF write port count {width}")

    masks = dict.fromkeys(STATIONS, 0)
    outputs = dict.fromkeys(STATIONS, 0)
    bindings = []
    for k, row in enumerate(rows):
        ranks = indexed(channels["u_cdb"][k], "gen_rank")
        if len(ranks) != 8:
            raise RuntimeError(f"{path}: incorrect size for CDB[{k}]")
        for r, entry in enumerate(ranks):
            if r >= len(row):
                pad = entry.find("begin[@name='gen_none']")
                if pad is None or [number(n) for n in pad.findall("contassign/const")] != [0, 0]:
                    raise RuntimeError(f"{path}: CDB[{k}][{r}] must be tied off")
                continue
            station_id = row[r] % 8 - 1
            station, local = STATIONS[station_id], row[r] // 8
            source = 7 * local + station_id
            wires = entry.findall("begin[@name='gen_source']/contassign")
            if {direct_wire(w) for w in wires} != {
                (("rs_valid_i", source), ("request", r)),
                (("rs_data_i", source), ("payload", r)),
                (("accept", r), ("rs_ready_o", source)),
            }:
                raise RuntimeError(f"{path}: incorrect wiring for {station}[{local}] at CDB[{k}][{r}]")
            bindings.append((station, local, k, r))
            masks[station] |= 1 << k
            outputs[station] |= 1 << local

        capture = channels["u_commit_stage"][k]
        clocked = {}
        for process in capture.findall("always"):
            if process.find("sentree/senitem[@edgeType='POS']/varref[@name='clk_i']") is None:
                continue
            for assignment in process.findall(".//assigndly"):
                dst = endpoint(assignment[1])
                if assignment[0].tag in ("sel", "varref"):
                    clocked[dst] = endpoint(assignment[0])
                elif dst[0] == "cdb_valid_q":
                    for value in assignment[0].iter("sel"):
                        if value.find("varref[@name='accept_cdb']") is not None:
                            clocked[dst] = endpoint(value)
                    if len(rows) == 1 and assignment[0].find(".//varref[@name='accept_cdb']") is not None:
                        clocked[dst] = ("accept_cdb", 0)
        for dest, source in (("cdb_q", "cdb_data_i"), ("cdb_phys_q", "lookup_phys"), ("cdb_valid_q", "accept_cdb")):
            if clocked.get((dest, k)) != (source, k):
                raise RuntimeError(f"{path}: missing capture {source}[{k}] to {dest}[{k}]")

    groups, policies = {}, {}
    for name, station in zip(ARITH, STATIONS[3:]):
        rs = datapath[name]
        ports = [i for i in range(8) if outputs[station] & (1 << i)]
        if number(rs.find("var[@name='Outputs']/const")) != outputs[station]:
            raise RuntimeError(f"{path}: wrong {station} output mask")
        prefix = "MULT" if station == "MUL" else station
        units = config[prefix + "_NUM_UNITS"]
        policy = config.get(prefix + "_RESULT_POLICY", 3)
        if policy == 3:
            policy = 2 if len(ports) > units else 0
        result = modules[rs.find("instance[@name='u_result']").get("defName")]
        policies[station] = number(result.find("var[@name='RESULT_POLICY']/const"))
        selector = ("gen_unit", "gen_entry", "gen_shared" if len(ports) > 1 else "gen_unit")[policy]
        if policies[station] != policy or result.find(f".//begin[@name='{selector}']") is None:
            raise RuntimeError(f"{path}: incorrect {station} result policy")
        if policy == 0:
            groups[station] = [ports[number(group.find(".//const"))] for group in indexed(rs, "gen_group")]
            if groups[station] != [ports[u % len(ports)] for u in range(units)]:
                raise RuntimeError(f"{path}: incorrect {station} execution-unit bindings")
    return dict(bindings=bindings, destinations=masks, local_ports=outputs, unit_ports=groups,
                result_policy=policies, registrations=len(rows), prf_ports=width)


def check_xml(path, config):
    # The testbench's colored diagnostic strings contain ESC, illegal in XML 1.0.
    root = ET.fromstring(path.read_bytes().replace(b"&#27;", b""))
    modules = {node.attrib["name"]: node for node in root.findall("netlist/module")}
    active = bool(config["BB_COMMIT_EN"])
    expected = dict.fromkeys(CELLS, 1)
    expected["u_alu"] = config["ALU_NUM_UNITS"]
    expected["u_blocks"] = int(active)
    expected["u_cdb_arbiter"] = config.get("NUM_CDB", 1)
    expected["u_mult"] = config["MULT_NUM_UNITS"]
    instances = {name: [] for name in CELLS}
    datapath = {}
    capacities = {}
    scopes = Counter()
    checked = set()
    merge_selectors = 0
    branch_selectors = {}

    for cell in root.findall("cells//cell"):
        name, hierarchy = cell.attrib["name"], cell.attrib["hier"]
        if ".u_backend." not in hierarchy:
            continue
        module = modules[cell.attrib["submodname"]]
        kind = module.attrib["origName"]
        if name in CELLS:
            if kind != CELLS[name]:
                raise RuntimeError(f"{path}: {hierarchy} is {kind}, expected {CELLS[name]}")
            instances[name].append(hierarchy)
            datapath[name] = module
            if name in DEPTHS:
                key = "Depth" if name == "u_rob" else "DEPTH"
                constant = module.find(f"var[@name='{key}']/const")
                capacities[name] = int(constant.attrib["name"].split("'h")[1], 16)
        if kind == "block_table":
            merge_selectors += len(module.findall(".//begin[@name='gen_merge']"))
        if ".u_branch_rs." in hierarchy and name in ("u_new_sel", "u_ex_sel", "u_cdb_sel"):
            parameter = "NUM_RESULTS" if name == "u_new_sel" else "FIXED_PRIORITY"
            constant = module.find(f"var[@name='{parameter}']/const")
            value = int(constant.attrib["name"].split("'h")[1], 16)
            branch_selectors[name] = (kind, value)
        if kind in SCOPES:
            checked.add(kind)
            count = len(module.findall(f".//begin[@name='{SCOPES[kind]}']"))
            enabled = active and (kind != "rs_alloc_fifo" or config.get("ALU_USE_FIFO", 0))
            if bool(count) != bool(enabled):
                raise RuntimeError(f"{path}: unexpected {SCOPES[kind]} count {count} in {hierarchy}")
            scopes[kind] += count

    counts = {name: len(paths) for name, paths in instances.items()}
    if capacities != DEPTHS:
        raise RuntimeError(f"{path}: changed capacity {capacities}, expected {DEPTHS}")
    if counts != expected:
        raise RuntimeError(f"{path}: cell counts {counts} differ from {expected}")
    if checked != set(SCOPES):
        raise RuntimeError(f"{path}: missing modules {set(SCOPES) - checked}")
    if merge_selectors != int(active and config["BB_MERGE_MODE"] != 0):
        raise RuntimeError(f"{path}: unexpected merge selector count {merge_selectors}")
    if scopes["physical_reg_status"] != active * config["PHYS_REGS"]:
        raise RuntimeError(f"{path}: expected one owner per physical register in block mode only")
    if branch_selectors != {
        "u_new_sel": ("prio_enc_multi", config["BU_ISSUE_WIDTH"]),
        "u_ex_sel": ("rr_arbiter", 1 - config["BU_EX_RR_ARBITER"]),
        "u_cdb_sel": ("rr_arbiter", 1 - config["BU_CDB_RR_ARBITER"]),
    }:
        raise RuntimeError(f"{path}: unexpected branch selectors {branch_selectors}")
    return dict(instances=instances, counts=counts, capacities=capacities, block_scopes=scopes, merge_selectors=merge_selectors,
                branch_selectors=branch_selectors, cdb=check_channels(path, config, datapath, modules))


def check_optimized(model, enabled):
    # The XML tree precedes constant folding. Also inspect untraced generated
    # code, where unused cancellation selectors and state can disappear.
    header, = model.glob("Vtb_bare___*root.h")
    backend = "\n".join(line for line in header.read_text().splitlines() if "__DOT__u_backend__DOT__" in line)
    if "__DOT__u_commit_stage__DOT__" not in backend:
        raise RuntimeError(f"{header}: missing backend signals")
    if "__DOT__owned_q" in backend:
        raise RuntimeError(f"{header}: redundant per-block ownership vector")
    markers = ("gen_sparse", "gen_blocks", "gen_owner", "gen_block_owner", "gen_held_request",
               "cdb_block_q", "exit_q", "block_q", "killed")
    found = [key for key in markers if f"__DOT__{key}__DOT__" in backend or f"__DOT__{key};" in backend]
    if found != (list(markers) if enabled else []):
        raise RuntimeError(f"{header}: unexpected block state or selectors {found}, enabled={enabled}")
    return found


def cases():
    for active in (0, 1):
        mode = "blocks" if active else "ordered"
        for width in (1, 2, 4, 8):
            for alus in ((1, 2) if width == 4 else (2,)):
                yield f"{mode}-w{width}-alu{alus}", dict(
                    BB_COMMIT_EN=active, BB_MERGE_MODE=0 if active else 2,
                    LEN5_MULTIPLE_ISSUES=width, ISSUE_WIDTH=width, ALU_ISSUE_WIDTH=width,
                    BU_ISSUE_WIDTH=1, BU_EX_RR_ARBITER=0, BU_CDB_RR_ARBITER=0,
                    ALU_NUM_UNITS=alus, MULT_NUM_UNITS=1, DIV_NUM_UNITS=1, FPU_NUM_UNITS=1,
                    PHYS_REGS=128)
        if active:
            for policy in (1, 2):
                yield f"blocks-w4-merge{policy}", dict(
                    BB_COMMIT_EN=1, BB_MERGE_MODE=policy, LEN5_MULTIPLE_ISSUES=4, ISSUE_WIDTH=4,
                    BU_ISSUE_WIDTH=1, BU_EX_RR_ARBITER=0, BU_CDB_RR_ARBITER=0,
                    ALU_ISSUE_WIDTH=4, ALU_NUM_UNITS=2, MULT_NUM_UNITS=1, DIV_NUM_UNITS=1,
                    FPU_NUM_UNITS=1, PHYS_REGS=128)
        for width, channels, alus in ((2, 2, 2), (4, 1, 4), (4, 2, 4), (4, 4, 1), (4, 4, 2), (4, 4, 4), (8, 8, 8)):
            base = dict(BB_COMMIT_EN=active, BB_MERGE_MODE=0, LEN5_MULTIPLE_ISSUES=width, ISSUE_WIDTH=width,
                        ALU_ISSUE_WIDTH=width, BU_ISSUE_WIDTH=1, BU_EX_RR_ARBITER=0, BU_CDB_RR_ARBITER=0,
                        ALU_NUM_UNITS=alus, MULT_NUM_UNITS=1, DIV_NUM_UNITS=1, FPU_NUM_UNITS=1,
                        PHYS_REGS=128, NUM_CDB=channels)
            yield f"{mode}-w{width}-alu{alus}-cdb{channels}", base
            if width == channels == 4 and alus == 2:
                for policy in (1, 2, 3):
                    yield f"{mode}-w4-alu2-cdb4-policy{policy}", dict(
                        base, ALU_RESULT_POLICY=policy, CDB_ROW0=0x0604, CDB_ROW1=0x0c02,
                        CDB_ROW2=0x140103, CDB_ROW3=0x1c0507)
            if active and width == channels == alus == 4:
                for label, overrides in (
                    ("priority", dict(CDB_ROW0=0x050406, BB_MERGE_MODE=1)),
                    ("moved", dict(CDB_ROW0=0x0504, CDB_ROW3=0x1c0607, BB_MERGE_MODE=2)),
                    ("0101", dict(CDB_ROW1=2, CDB_ROW2=0x010c03, CDB_ROW3=7)),
                    ("1010", dict(CDB_ROW0=0x0605, CDB_ROW1=0x0402, CDB_ROW2=0x0103, CDB_ROW3=0x0c07)),
                    ("swapped", dict(CDB_ROW0=0x06050c, CDB_ROW1=2, CDB_ROW2=0x010403, CDB_ROW3=7)),
                    ("holes", dict(CDB_ROW0=0x06053c14, CDB_ROW1=2, CDB_ROW2=0x0103, CDB_ROW3=7)),
                    ("two-mul", dict(CDB_ROW0=0x0504, CDB_ROW1=0x0c0d, CDB_ROW2=0x030201, CDB_ROW3=0x0607,
                                     MULT_NUM_UNITS=2)),
                    ("rs-ports", dict(CDB_ROW0=0x0f060504, CDB_ROW1=0x0e0c02, CDB_ROW2=0x0d011403,
                                      MULT_RESULT_POLICY=1, DIV_RESULT_POLICY=2)),
                ):
                    yield f"{mode}-w4-cdb4-{label}", dict(base, **overrides)
        # Also elaborate the optional allocation queues to check their owners.
        fifo = {f"{unit}_USE_FIFO": 1 for unit in ("ALU", "MULT", "DIV", "FPU", "BU", "LSU")}
        for merge in ((1, 2) if active else (2,)):
            yield f"{mode}-fifo-merge{merge}", dict(
                BB_COMMIT_EN=active, BB_MERGE_MODE=merge, LEN5_MULTIPLE_ISSUES=4, ISSUE_WIDTH=4,
                BU_ISSUE_WIDTH=2, BU_EX_RR_ARBITER=int(merge == 1), BU_CDB_RR_ARBITER=int(merge == 2),
                ALU_ISSUE_WIDTH=4, ALU_NUM_UNITS=2, MULT_NUM_UNITS=1, DIV_NUM_UNITS=1,
                FPU_NUM_UNITS=1, PHYS_REGS=128, **fifo)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fusesoc", default=os.getenv("FUSESOC", "fusesoc"))
    parser.add_argument("--verilator", default=os.getenv("VERILATOR", "verilator"))
    parser.add_argument("--output", type=Path, default=ROOT / "build/block-hierarchy")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    run([args.fusesoc, "--cores-root=.", "run", "--no-export", "--target=sim", "--tool=verilator",
         "--setup", f"--build-root={output}", "polito:len5:len5"], ROOT, output / "setup.log")
    model = output / "sim-verilator"
    manifest, = model.glob("polito_len5_len5_*.vc")
    common = ["--timing", "--timescale", "1ps/1ps", "-Werror-UNOPTFLAT", "-Werror-IMPLICIT",
              "-Werror-LATCH", "-Werror-MULTIDRIVEN", "-Werror-SELRANGE", "-f", manifest.name]
    report = {}
    for name, config in cases():
        options = list(common)
        for key, value in config.items():
            if key.startswith("CDB_ROW"):
                options.extend([f"-G{key}_HI={value >> 32}", f"-G{key}_LO={value & 0xffffffff}"])
            else:
                options.append(f"-G{key}={value}")
        xml = output / (name + ".xml")
        run([args.verilator, "-Wno-DEPRECATED", "--xml-only", "--xml-output", str(xml), *options],
            model, output / (name + ".log"))
        result = check_xml(xml, config)
        if name in ("ordered-w4-alu2", "blocks-w4-alu2"):
            run([args.verilator, *options], model, output / (name + "-model.log"))
            result["optimized_markers"] = check_optimized(model, bool(config["BB_COMMIT_EN"]))
        report[name] = dict(config=config, **result)
        print(f"PASS {name} ALU={result['counts']['u_alu']} MUL={result['counts']['u_mult']} "
              f"DIV=1 FPU=1 CDB={result['cdb']['registrations']} "
              f"tables={result['counts']['u_blocks']} merge={result['merge_selectors']}", flush=True)
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()

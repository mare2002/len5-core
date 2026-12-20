"""Cost the native Exit TAGE memory choices without running a workload.

See private/python/system_level/NATIVE_HARDWARE.md for port schedules, area
assumptions and excluded logic. Costs are sensitivity parameters, not PPA.
"""

import argparse
import json
from math import ceil, isfinite

from .native_study import design
from .predictor_hardware import log_width


def structure(ledger, option, banks, quantum, min_depth):
    """Split the selected direction arrays. A read tree means one full read port."""
    sram = rounded = macros = registers = decodes = enables = 0
    prediction = training = active_prediction = active_training = 0
    prediction_width = training_width = cache = 0
    # D and F serialize live reads, G serializes cache misses, H reads a replica.
    extra = int(option in "DFGH")
    for name, memory in ledger.items():
        if memory["group"] != "direction" or not memory["sram"]:
            continue
        depth, width = memory["depth"], memory["word_bits"]
        prediction_width += width
        bim = name == "bim"
        assert memory["instances"] == 1 and (bim or name.endswith("_records"))
        if bim:
            reg = width if option == "C" else 0
        elif option in "BC" or option == "D" and name in ("t0_records", "t1_records"):
            reg = width
        elif option == "E":
            reg = 5  # C, U
        elif option == "F":
            reg = width - 6  # valid, tag, U
        else:
            reg = 0
        if reg:
            registers += depth * reg
            decodes += depth
            # Separate masked U planes, or eight independently enabled BIM lanes.
            enables += depth * (8 if bim else 3)
            prediction += (depth - 1) * reg
            training += (depth - 1) * reg
            active = (depth // banks - 1 + banks - 1) * reg
            active_prediction += active
            active_training += active
        if ram := width - reg:
            duplicate = option == "H" and not bim
            copies = 1 + duplicate
            macros += copies
            sram += copies * depth * ram
            rounded += copies * max(min_depth, depth) * ceil(ram / quantum) * quantum
            if duplicate:
                extra += ram  # held output of the second 1R1W instance
            if option in "DFGH" and not bim:
                training_width += ram
        if option == "G" and not bim:
            # Training-only direct-mapped write-through row cache, four slots per table.
            line = width + 1 + log_width(depth) - 2
            cache += 4 * line
            decodes += 4
            enables += 4
            training += 3 * line
            active_training += 3 * line

    assert prediction_width == 118 and registers + sram == 21504 + (17408 if option == "H" else 0)
    return dict(sram=sram, rounded=rounded, macros=macros, registers=registers,
                cache=cache, extra=extra, prediction_output=prediction_width,
                decoded_rows=decodes, write_groups=enables, prediction_mux2=prediction,
                training_mux2=training, active_prediction_mux2=active_prediction,
                active_training_mux2=active_training, training_sram_width=training_width)


def price(s, sram_bit, sram_fixed, ff, mux, decode, gate):
    return (s["rounded"] * sram_bit + s["macros"] * sram_fixed
            + (s["registers"] + s["cache"] + s["extra"] + s["prediction_output"]) * ff
            + (s["prediction_mux2"] + s["training_mux2"]) * mux
            + s["decoded_rows"] * decode + s["write_groups"] * gate)


def estimate(control, banks=1, quantum=None, custom=None, savings=None):
    area = control["config"]["predictor_area"]
    ledger = control["layout"]["memories"]
    quantum = area["width_quantum"] if quantum is None else quantum
    costs = {}
    for scenario, c in area["scenarios"].items():
        ff = c["reg_bit"]
        costs[scenario] = (c["sram_bit"], c["sram_fixed"], ff, .36 * ff, 1.1 * ff, .8 * ff)
    if custom:
        costs["custom"] = custom
    if (quantum < 1 or banks not in (1, 2, 4, 8, 16, 32, 64, 128)
            or any(not isfinite(x) or x < 0 for c in costs.values() for x in c)
            or any(c[2] == 0 for c in costs.values())):
        raise ValueError("invalid SRAM rounding, bank count or area assumptions")
    # Common state contains everything except the 7 direction memories and held outputs.
    fixed = {}
    for scenario, (bit, overhead, ff, *_) in costs.items():
        total = 0
        for m in ledger.values():
            if m["sram"] and m["group"] == "direction":
                continue
            if m["sram"]:
                bits = max(m["depth"], area["sram_min_depth"]) * ceil(m["word_bits"] / quantum) * quantum
                total += m["instances"] * (bits * bit + overhead) + m["held_output_bits"] * ff
            else:
                total += m["array_bits"] * ff
        fixed[scenario] = total

    options = {}
    for name in "ABCDEFGH":
        s = structure(ledger, name, banks, quantum, area["sram_min_depth"])
        saved = (savings or {}).get(name, 0)
        options[name] = dict(s, saved=saved, total_bits=control["total"] + s["cache"] + s["extra"]
                             + s["sram"] + s["registers"] - 21504 - saved, area={})
        for scenario, c in costs.items():
            baseline = options["A"]
            array = price(s, *c)
            delta = array - price(baseline, *c)
            options[name]["area"][scenario] = dict(memory=array, integrated=fixed[scenario] + array - saved * c[2],
                                                   break_even_ff=delta / c[2],
                                                   net_delta=delta - saved * c[2])
    assert options["B"]["training_mux2"] == 17306
    assert options["C"]["prediction_mux2"] == 21386
    assert options["G"]["cache"] == 560
    if quantum == area["width_quantum"]:
        reference = control["layout"]["area"]["central"]["totals"]["sram"]["integrated_um2"]
        original = options["A"]["area"]["central"]["integrated"] + options["A"]["saved"] * costs["central"][2]
        assert abs(original - reference) < 1e-6
    return dict(costs=costs, banks=banks, quantum=quantum, options=options)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--banks", type=int, default=1, help="isolated subarrays per register table")
    parser.add_argument("--quantum", type=int, help="SRAM width rounding in bits")
    parser.add_argument("--custom", type=float, nargs=6,
                        metavar=("SRAM_BIT", "SRAM_FIXED", "FF", "MUX2", "DECODE", "GATE"))
    parser.add_argument("--saved", action="append", nargs=2, metavar=("OPTION", "BITS"), default=[],
                        help="net non-array register savings vs A, excluding modeled cache and extra")
    args = parser.parse_args()
    _, control = design("edge", 0)
    try:
        saved = {name: int(bits) for name, bits in args.saved}
        if saved.keys() - set("ABCDEFGH") or len(saved) != len(args.saved):
            raise ValueError("provide at most one saving per option A through H")
        result = estimate(control, args.banks, args.quantum, args.custom, saved)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

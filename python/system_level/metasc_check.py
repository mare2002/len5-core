"""Independent cross-checks on the immutable plans, memory counts and matched calls."""
from collections import Counter
import argparse
import csv
from pathlib import Path

from .metasc_report import LIVE, algorithm
from .sc_report import write_rows
from .sc_study import read


def register_bill(spec):
    """Rebuild the physical field multiplicities from the SC description."""
    sc = spec["config"]["frontend"]["tage"]["corrector"]
    m = sc.get("metadata",{})
    kind, n = m.get("mode","live"), m.get("depth",0)
    flags = {"first":1,"pred":2,"blocked":1}.get(m.get("rule"),0)
    size = m.get("pool",0)
    p = m.get("precision",3)
    groups = 8//sc["group"]
    stem = sum(x.bit_length()-1 for x in sc["rows"])
    row = 8 + groups*2
    armed = kind in ("refresh","kill")
    side = stem if armed else 0
    if m.get("folded"):
        side = 16+sum(x.bit_length()-1 for x in sc["rows"][-2:])
    flags += int(kind=="kill")
    trail = m.get("trail",0)
    if kind=="age":
        side = (n+1+trail).bit_length()
    one = bundle = 0
    if size:
        one = bundle = (size-1).bit_length()+1
        if m.get("at_iq"):
            bundle = 22*m.get("ranks",0) or 6*row
    elif kind!="live":
        one = p*6
        bundle = (8+(p-1)*groups)*6
    lane = one + flags + side
    group = bundle + flags*8 + side
    word = stem+3+18+(1 if m.get("carry") else 6)
    if m.get("byte"):
        lane += 3*6
        word = stem+1+36+(1 if m.get("carry") else 6)
    if kind=="bank":
        word = stem + 6*7
    elif kind=="merge":
        word = stem + 6*((groups-1).bit_length()+2+2*sc["group"])
    pipe = 0
    if m.get("delay"):
        pipe = 1+stem+3+4+flags+int(m.get("rule") in ("accepted","help","feedback","contest"))
        pipe += (size-1).bit_length() if size else 18
        pipe += 6*int(m.get("proof",False))
        pipe += 18*int(m.get("byte",False))
    extra_stage = bool(sc.get("extra_cycle"))
    # Targeted at these fixed packed-W3 designs. Any new stage encoding
    # should trigger a discrepancy rather than silently changing accounting.
    mem = sum(sc["rows"])*row
    pool_width = 22*m.get("ranks",0) or 6*row
    return dict(sram=mem if kind!="live" else 0,rf=mem if kind=="live" else 0,
                q=6*row,score_stage=76*extra_stage,overlap=741*extra_stage,
                holders=group*(6+extra_stage),iq=16*lane,btq=16*lane,
                publish=n*word,tag_filter=trail*(24+(groups-1).bit_length()),
                feed=42*armed,service=pipe,pool_array=size*pool_width,pool_q=pool_width if size else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    args = parser.parse_args()
    root = args.root
    with (root/"costs.csv").open() as f:
        costs = {r["profile"]:r for r in csv.DictReader(f)}
    with (root/"manifest.csv").open() as f:
        jobs = list(csv.DictReader(f))
    specs,paths,live,counts = {},{},{},Counter()
    for j in jobs:
        name,folder = j["profile"],root/j["label"]
        if name not in specs:
            specs.update(read(folder/"designs.json"))
        k = (j["stage"],j["seed"],j["work"])
        paths[k,name] = folder/(j["work"]+"."+name+".json")
        parent = costs[name]["parent"]
        if parent in LIVE and "__m" in name:
            key,m = algorithm(specs[name])
            if m.get("mode")=="live" or name==LIVE[parent]:
                live[parent,key] = name
    bits,checks = [],[]
    for name,spec in specs.items():
        if name not in costs:
            continue
        row = costs[name]
        p = row["parent"]
        if p not in LIVE or "__m" not in name:
            continue
        sc = spec["config"]["frontend"]["tage"]["corrector"]
        if not sc or sc.get("shared_low")!=2:
            continue
        fields = register_bill(spec)
        total = sum(fields.values())
        delta = int(row["implementation_bits"])-int(costs[p]["implementation_bits"])
        assert total==delta,(name,fields,total,delta)
        flops = total-fields["sram"]-fields["rf"]-fields["pool_array"]
        assert flops==int(row["flops"])-int(costs[p]["flops"]),name
        bits.append(dict(profile=name,parent=p,**fields,increment=total,flops=flops,
                         padded_increment=int(row["padded"])-int(costs[p]["padded"])))
    for (k,name),path in paths.items():
        s = specs[name]
        p = costs[name]["parent"]
        if p not in LIVE or "__m" not in name:
            continue
        key,m = algorithm(s)
        row = read(path)
        c = row["counts"]
        mode = m.get("mode")
        if not mode or mode=="live":
            continue
        assert not c.get("sc_live_reads",0) and not c.get("sc_meta_expired",0)
        assert not c.get("bp_ring_mismatch:train",0) and not c.get("bp_ring_overwritten:train",0)
        d = row["forwarding"]
        assert len(set(d["all_array_reads"]))==1
        counts["strict_calls"]+=1
        data = dict(stage=k[0],seed=k[1],work=k[2],profile=name,full_array_service_reads=0,
                    launches_including_warm=d["all_array_reads"][0],
                    banks_written_including_warm=sum(d["all_array_writes"]),
                    receipt_pending_end=d.get("unretired_service","unrecorded"),
                    measured_services=c.get("sc_meta_services",0),
                    measured_prediction_bank_reads=c.get("sc_physical_reads",0),
                    measured_bank_writes=c.get("sc_writes",0))
        # A single omission during warm-up can change the entire measured path.
        # Partial-proof services are uncertified even when some cells can step.
        for field in ("stale","incorrect","suppressed","gate"):
            data["warm_"+field] = d["warmup"].get(field,0) if "warmup" in d else ""
        data["measured_suppressed"] = c.get("sc_meta_suppressed",0)
        data["measured_partial"] = c.get("sc_meta_partial",0)
        if mode in ("refresh","age","kill"):
            assert c.get("sc_meta_incorrect",0)==0
            assert not data["warm_incorrect"]
        ref = live.get((p,key))
        if ref and (k,ref) in paths:
            other = read(paths[k,ref])
            def comparable(r):
                return {a:b for a,b in r["counts"].items() if b and
                        not a.startswith("sc_meta_") and a!="sc_live_reads"}
            equal = all(row[a]==other[a] for a in ("cycles","misses","delay","warmup_cycles",
                        "banks","detail","boundary_overhang","timing","stream"))
            data.update(reference=ref,all_measured_counts_equal=equal and comparable(row)==comparable(other))
            if mode=="refresh":
                assert data["all_measured_counts_equal"],(name,k)
                counts["exact_checked"]+=1
        checks.append(data)
    write_rows(root/"independent_bits.csv",bits)
    write_rows(root/"integrity.csv",checks)
    print(len(bits),"packed ledgers verified",dict(counts))


if __name__=="__main__":
    main()

"""Publish paired evidence after sc_report validates the raw checkpoints."""
from argparse import ArgumentParser
import csv
from collections import defaultdict
from html import escape
from math import ceil, floor
from pathlib import Path
import shlex

from .sc_study import ROOT, atomic, read
from .sc_report import write_rows


def rows(root, name):
    with (root/(name+".csv")).open() as f:
        return list(csv.DictReader(f))


def pct(f):
    return f"{100*(float(f)-1):+.3f}%" if f else "—"


def table(header, data):
    columns = header.split("|")
    out = ["| " + " | ".join(columns) + " |","|---|" + "---:|"*(len(columns)-1)]
    for row in data:
        assert len(row)==len(columns), row
        out.append("| " + " | ".join(map(str,row)) + " |")
    return "\n".join(out)


def cycle_score(r):
    return (int(r["cycles"]),int(r["misses"]),int(r["integrated_bits"]))


def family(r):
    if r["extra_latency"]!="0":
        return "Timing sensitivity"
    if r["family"]=="A":
        return "Full TAGE"
    if r["family"]=="C":
        return "Capacity and tag changes"
    return "One signed exit" if int(r["tagged_bits"])==17408 else "Additional ways"


def delta(r, which):
    c,m = (r.get(k+"_vs_"+which) for k in ("cycles","misses"))
    return "—" if not c else f"{int(c):+,} / {int(m):+,}"


def number(r, col):
    return int(r.get(col) or 0)


def overview(points, focus, works, selected):
    lines = [
        "# Pooled results by design",
        "Each row within a seed covers the same 475,123 measured instructions and "
        "62,958 conditionals on 13 Embench calls after 486,434 warm-up instructions. "
        "Order within a group is by total cycles, with misses then integrated bits breaking ties. "
        "Differences are candidate minus reference, in cycles / misses. Lower is better for both. "
        "IPC changes use the ratio of pooled IPCs. The geometric column is a secondary equal-workload statistic. "
        "The full+SC column uses `"+selected+"`. "
        "A dash indicates no matched parent in that batch population. "
        "A star denotes a non-dominated point in (cycles, misses, integrated bits) across that seed. "
        "Different timing and cell types may have different physical costs even at equal modeled bits.",
        "The [complete CSV](../../../build/simulation/sc-20261220/whole.csv) includes every workload aggregate, "
        "geometry, storage split, phase and training event count. [Per workload](../../../build/simulation/sc-20261220/workloads.csv) "
        "and [leave-one-out](../../../build/simulation/sc-20261220/sensitivity.csv) data include the less successful candidates too."]
    for seed in sorted(set(r["seed"] for r in points),key=lambda k:(k!="42",k)):
        current = [r for r in points if r["seed"]==seed]
        lines.append("## Seed "+seed)
        for name in ("Full TAGE","One signed exit","Additional ways","Capacity and tag changes","Timing sensitivity"):
            entries = sorted((r for r in current if family(r)==name),key=cycle_score)
            if not entries:
                continue
            lines.append("### "+name)
            lines.append(table("Profile|Cycles|IPC|Misses|MPKI|∆ IPC vs Full|vs Full|vs Full+SC|vs SC-off|Geo IPC ∆|Worst vs Full|Direction|Integrated",
                [(("★ " if r["frontier"]=="1" else "")+"`"+r["profile"]+"`",
                  f"{int(r['cycles']):,}",f"{float(r['ipc']):.5f}",r["misses"],f"{float(r['mpki']):.3f}",
                  pct(r.get("rel_full")),delta(r,"full"),delta(r,"full_sc"),delta(r,"parent"),
                  pct(r.get("geo_rel")),(r.get("worst") or "")+" "+pct(r.get("worst_rel")),
                  f"{number(r,'direction_bits'):,}",f"{number(r,'integrated_bits'):,}") for r in entries]))
        ranked = {r["profile"]:r for r in current}
        panel=[ranked[p] for p in focus if p in ranked]
        if not panel:
            continue
        for col in range(0,len(panel),5):
            subset=panel[col:col+5]
            lines.append("### Matched workload counts")
            lines.append("Cells give cycles / conditional misses. The committed column is common to all designs.")
            matrix=defaultdict(dict)
            for r in works:
                if r["seed"]==seed:
                    matrix[r["work"]][r["profile"]]=r
            names=[r["profile"] for r in subset]
            lines.append(table("Timed call|Committed|"+"|".join("`"+n+"`" for n in names),
                [(w,data[names[0]]["n"],*(data[n]["cycles"]+" / "+data[n]["misses"] for n in names))
                 for w,data in sorted(matrix.items())]))
        if seed == "42":
            lines.append("### Storage and transport")
            lines.append("SRAM counts all integrated macros. RF is live direction arrays only. Other registers include "
                         "the training and recovery machinery. Q counts SRAM outputs. The first four numeric columns "
                         "sum to the comparable total. Reserve adds old-data launch guards and stalled-response "
                         "state. BTQ and forwarding are included. The slot column is one BTQ entry.")
            costs = ("sram_bits","direction_rf_bits","registers_other_bits","sram_output_bits")
            for r in panel:
                assert sum(number(r,k) for k in costs)==number(r,"integrated_bits")
            lines.append(table("Profile|SRAM|RF|Other registers|Q|Slot|BTQ|Forward|Reserve|With reserve",[
                (r["profile"],*(number(r,k) for k in costs),r["btq_slot"],r["btq_bits"],r["forward_bits"],
                 number(r,"implementation_bits")-number(r,"integrated_bits"), r["implementation_bits"])
                for r in panel]))
        lines.append("### Timing and correction outcomes")
        lines.append("Within-run rescue and damage use reached evidence. Changed slot requires two physical exits. "
                     "Early, final and backend are redirect counts. Taken errors missed T. False T means an NT was predicted T.")
        lines.append(table("Profile|Missed T|False T|Scored|Attempts|Accepted|Lane fixed / hurt|Exit fixed / hurt|Other wrong|Unknown|Slot changed|Prefix saved|Early / final / backend",
            [(r["profile"],r["missed_taken"],r["false_taken"],number(r,"sc_reached"),number(r,"sc_attempt"),number(r,"sc_accepted"),
              f"{number(r,'sc_fixed')} / {number(r,'sc_harmed')}",
              f"{number(r,'sc_exit_rescue')} / {number(r,'sc_exit_damage')}",number(r,"sc_exit_different_wrong"),
              number(r,"sc_inconclusive"),number(r,"sc_slot_change"),number(r,"sc_prefix_rescue"),
              " / ".join(r[k+"_redirects"] for k in ("l1","final","backend"))) for r in panel]))
        lines.append("### Measured training activity")
        lines.append("Reads count logical selected prediction banks. Co-issued means a weight mask and TAGE activity share a bank slot. "
                     "Live reads are training operand reads. The CSV tracks training conflicts and silent writes separately.")
        lines.append(table("Profile|Correct-path drops|Mean delay|Tag allocations|Evictions|Raw TAGE writes|SC reads|SC writes|Co-issued|Stale weights|Live tags / SC|BTQ bits|SC bits/lane",
            [(r["profile"],r["btq_dropped_correct_path"],f"{float(r['delay']):.1f}",number(r,"tage_training_allocations"),
              r["evictions"],number(r,"tage_training_writes"),number(r,"sc_physical_reads"),number(r,"sc_writes"),
              number(r,"sc_mask_joins"),number(r,"sc_stale"),f"{r['live_tag_reads']} / {number(r,'sc_live_reads')}",
              r["btq_bits"],r["sc_transport"]) for r in panel]))
    return "\n\n".join(lines)+"\n"


def budgets(points, root):
    """Rank equal work under each distinct meaning of the two bit limits."""
    by_name = {r["profile"]:r for r in points}
    fits = defaultdict(list)
    for r in points:
        if r["extra_latency"] != "0":
            continue
        cost_fields = ("direction_bits","direction_and_history_bits","integrated_bits",
                       "implementation_direction_history","implementation_bits")
        charged = [number(r,k) for k in cost_fields]
        assert 0 < charged[0] <= charged[1] <= charged[2]
        if r["family"]=="C":
            kind = {"strict":"RF strict","context":"RF context"}.get(r["visibility"],"SRAM")
            arm = kind + (" + SC" if number(r,"sc_array_bits") else " plain")
            scope = "Entire predictor"
        else:
            if r["parent"] not in ("full","dual","dual_tail") or not number(r,"sc_array_bits"):
                continue
            arm = r["parent"]
            scope = "Additional SC"
            p = by_name[arm]
            charged = [value-number(p,k) for value,k in zip(charged,cost_fields)]
            assert charged[0] == sum(number(r,k) for k in ("sc_array_bits","sc_local_bits","sc_control_bits"))
            assert charged[2] == int(r["bits_vs_parent"])
        for cap in (3000,4000):
            for bound,bits in (("payload",charged[0]),("direction + history",max(charged[1],charged[3])),
                               ("integrated",max(charged[2],charged[4]))):
                if bits<=cap:
                    fits[scope,cap,bound,arm].append((r,charged))
    out = []
    for (scope,cap,bound,arm), entries in sorted(fits.items()):
        fastest = min(entries,key=lambda pair:cycle_score(pair[0]))
        cleanest = min(entries,key=lambda pair:(int(pair[0]["misses"]),cycle_score(pair[0])))
        for r,cost in sorted(entries,key=lambda pair:cycle_score(pair[0])):
            out.append(dict(scope=scope,cap=cap,bound=bound,arm=arm,profile=r["profile"],
                            fastest=int(r is fastest[0]),fewest_misses=int(r is cleanest[0]),
                            payload=cost[0],direction_history=cost[1],integrated=cost[2],
                            direction_history_reserved=cost[3],integrated_reserved=cost[4],
                            **{k:r[k] for k in ("cycles","misses","ipc","mpki","parent","bits_vs_parent",
                                               "cycles_vs_parent","misses_vs_parent","integrated_bits")}))
    write_rows(root/"budgets.csv",out)
    text = ["# Seed 42 capacity limits",
            "Each row is the fastest complete matched point tested in its group. Parent and cap are fixed within a group. "
            "The [CSV](../../../build/simulation/sc-20261220/budgets.csv) also flags the fewest misses under each ceiling. "
            "All counts use the same 475,123 instructions. Rows apply the limit to the named column only.",
            "Additional cost is measured against the exact parent with SC off. Entire cost includes the primary predictor. "
            "Payload counts learning arrays and persistent correction controls. Direction + history includes outputs, "
            "bypasses and shared history. Integrated includes transport and BTQ. Limits on these last two columns "
            "also require a fit with the launch and stall reserve shown in the CSV. No entire frontend fits 4,000 bits. "
            "An absent group has no measured fit. Logical fits give no guarantee of macro packing or timing."]
    for scope in ("Additional SC","Entire predictor"):
        text += ["## "+scope,table("Cap|Limit applied to|Control or technology|Fastest|Payload|Direction + history|Integrated|Cycles|Misses|IPC|MPKI",[
            (v["cap"],v["bound"],v["arm"],f"`{v['profile']}`",v["payload"],v["direction_history"],v["integrated"],
             v["cycles"],v["misses"],f"{float(v['ipc']):.5f}",f"{float(v['mpki']):.3f}")
            for v in out if v["fastest"] and v["scope"]==scope])]
    return "\n\n".join(text)+"\n"


def commands(root):
    commands=[]
    for p in root.glob("*/plan.json"):
        batch=read(p)
        args=[batch["stage"],p.parent.name,*batch["profiles"],"--seed",str(batch["seed"]),
              "--mode",str(batch["mode"]),"--workers","6","--work",*batch["windows"]]
        if batch["trace"]:
            args += ["--trace",*batch["trace"]]
        commands.append(dict(start=read(p.parent/"status.json")["start"],batch=p.parent.name,
                             args=shlex.join(args)))
    write_rows(root/"commands.csv",sorted(commands,key=lambda r:r["start"]))


def chart(points, focus):
    """A static SVG with exact counts in each marker's title."""
    base = next(r for r in points if r["profile"]=="full")
    ref = float(base["ipc"])
    area = [r for r in points if r["extra_latency"]=="0"]
    low = min(86,2*floor(min(50*float(r["ipc"])/ref for r in area)))
    high = max(102,2*ceil(max(50*float(r["ipc"])/ref for r in area)))
    step = 2 if high-low<=20 else 4
    right = max(150,ceil(max(int(r["direction_bits"]) for r in area)/10000)*10)
    def percent_y(v):
        return 434-356*(v-low)/(high-low)
    def x(r):
        return 92+1020*int(r["direction_bits"])/(1000*right)
    def y(r):
        return percent_y(100*float(r["ipc"])/ref)
    svg=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1160 514" role="img">',
         '<title>Seed 42 pooled IPC relative to full TAGE and direction storage</title>',
         '<rect width="1160" height="514" fill="#f7f9fc"/>',
         '<g font-family="sans-serif" font-size="14" fill="#173143">',
         '<text x="32" y="29" font-weight="bold" font-size="20">Pooled IPC relative to Full · 13 complete calls · seed 42</text>',
         '<text x="32" y="54">Same response latency. Each point is one measured predictor. Horizontal position counts direction state only.</text>']
    for v in range(100,low-1,-step):
        h=percent_y(v)
        stroke="#37617b" if v==100 else "#c4d3dc"
        svg+=[f'<text x="71" text-anchor="end" y="{h+5}">{v}%</text>',
              f'<path d="M82 {h}H1125" stroke="{stroke}" stroke-dasharray="4 3"/>']
    for v in range(0,right+1,20):
        svg.append(f'<text x="{92+1020*v/right}" y="459" text-anchor="middle">{v}k</text>')
    palette={"A":"#1c6190","B":"#008166","C":"#ab550b"}
    for r in sorted(area,key=lambda a:a["profile"] in focus):
        cx,cy=x(r),y(r)
        assert 85<=cx<=1127 and 59<=cy<=440
        radius=6 if r["profile"] in focus else 3.6
        svg.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{radius}" stroke="white" '
                   f'fill="{palette[r["family"]]}"><title>{escape(r["profile"])} · {r["direction_bits"]} bits · '
                   f'{r["cycles"]} cycles · {r["misses"]} misses</title></circle>')
    svg.append('<text x="92" y="494">Direction bits</text>')
    for i,(group,text) in enumerate(zip("ABC",["Full per-slot","Native Exit","Changed capacity or tag"])):
        svg.append(f'<text x="{374+i*232}" y="494" fill="{palette[group]}" font-weight="bold">{text}</text>')
    svg.append('</g></svg>')
    return "\n".join(svg)


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("--out",type=Path,default=Path("private/python/system_level"))
    parser.add_argument("--reference",required=True)
    parser.add_argument("focus",nargs="+")
    args=parser.parse_args()
    data=rows(args.root,"whole")
    primary=[r for r in data if r["seed"]=="42"]
    assert set(args.focus+[args.reference]) <= {r["profile"] for r in primary}
    assert next(r for r in primary if r["profile"]==args.reference)["cycles_vs_full_sc"]=="0"
    atomic(args.out/"SC_RESULTS.md",overview(data,args.focus,rows(args.root,"workloads"),args.reference))
    atomic(args.out/"SC_POOLED.svg",chart(primary,args.focus))
    atomic(args.out/"SC_BUDGETS.md",budgets(primary,args.root))
    commands(args.root)


if __name__=="__main__":
    main()


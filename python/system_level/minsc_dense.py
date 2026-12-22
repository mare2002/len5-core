"""Factor the dense reference into timing, admission, and guard effects."""
from pathlib import Path
import sys

from .minsc_progress import rows
from .minsc_report import DENSE, PAIR, SEEDS
from .sc_report import write_rows

VARIANTS=dict(off="",same="__dense__snoop",stage=DENSE,late=DENSE+"__backdeep",
              early=DENSE.replace("prebound","predeep"),approval=DENSE+"__choice",
              both=DENSE.replace("prebound","predeep")+"__choice")


def table(root):
    cohort=("full",*PAIR)
    single=[]
    differences=[]
    for kind in ("whole","calls"):
        data={(r["profile"],int(r["seed"]),r.get("work","all")):r for r in rows(root,kind)
              if r["stage"]=="whole" and r["profile"] in {p+s for p in cohort for s in VARIANTS.values()}}
        for w in sorted({j[-1] for j in data}):
            for seed in SEEDS:
                for p in cohort:
                    def metrics(v,base=p):
                        r=data[base+VARIANTS[v],seed,w]
                        return tuple(int(r[k]) for k in ("cycles","misses"))
                    for v,q in VARIANTS.items():
                        r=data[p+q,seed,w]
                        info=dict(seed=seed,work=w,parent=p,variant=v,profile=p+q)
                        for k in ("cycles","misses","ipc","mpki","sc_fixed","sc_harmed","sc_slot_change",
                                  "sc_exit_different_wrong","sc_exit_rescue","sc_exit_damage","sc_inconclusive",
                                  "sc_stage_bypasses","sc_overlap_reads","sc_overlap_replays","sc_trust_blocked",
                                  "sc_physical_reads","sc_eligible","sc_writes","sc_silent","btq_dropped",
                                  "l1_redirects","final_redirects","backend_redirects","sc_trust_writes"):
                            info[k]=r.get(k) or 0
                        if v not in ("off","same"):
                            info["wait"]=int(info["sc_physical_reads"])//6-int(info["sc_stage_bypasses"])
                            assert info["wait"]>=0
                        for j,k in enumerate(("cycles","misses")):
                            delta=metrics(v)[j]-metrics("off")[j]
                            info["delta_"+k]=delta
                            info["vs_full_"+k]=metrics(v)[j]-metrics(v,"full")[j]
                            info["benefit_vs_full_"+k]=metrics(v,"full")[j]-metrics("off","full")[j]-delta
                        info["feedback"]=info["delta_misses"]-int(info["sc_harmed"])+int(info["sc_fixed"])
                        single.append(info)
                    for base,changed in (("same","stage"),("stage","late"),("stage","early"),("late","early"),
                                         ("stage","approval"),("early","both"),("approval","both")):
                        a,b=data[p+VARIANTS[base],seed,w],data[p+VARIANTS[changed],seed,w]
                        diff=dict(parent=p,seed=seed,work=w,before=base,after=changed)
                        for k in ("cycles","misses","sc_fixed","sc_harmed","sc_overlap_replays","sc_stage_bypasses",
                                  "sc_inconclusive","sc_eligible","sc_writes","sc_trust_blocked","btq_dropped",
                                  "backend_redirects","final_redirects"):
                            diff[k]=int(b.get(k) or 0)-int(a.get(k) or 0)
                        diff["drift"]=diff["misses"]+diff["sc_fixed"]-diff["sc_harmed"]
                        differences.append(diff)
    write_rows(root/"dense.csv",single)
    write_rows(root/"switches.csv",differences)


if __name__=="__main__":
    table(Path(sys.argv[1]))

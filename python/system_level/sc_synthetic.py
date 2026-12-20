"""Signed-exit synthetic cases and bounded trace replay, never an IPC estimate."""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path

from .native_study import CASES
from .training_study import replay
from .sc_profiles import design
from .sc_report import write_rows
from .sc_study import atomic, ROOT, digest, SOURCES, read


def simulate(root,names):
    base=root/"synthetic"
    base.mkdir(exist_ok=True,parents=True)
    jobs=[]
    manifest=dict(cases=CASES,profiles=names,seed=42,delays=[0,4,12],
                  sources={k:sha256(v).hexdigest() for k,v in SOURCES.items()})
    if (base/"manifest.json").is_file():
        assert digest(read(base/"manifest.json"))==digest(manifest)
    atomic(base/"manifest.json",manifest)
    for profile in names:
        s=design(profile)[1]
        cfg=s["config"]
        assert not (cfg["frontend"]["tage"]["corrector"] or {}).get("reindex")
        dest=base/(profile+".json")
        if dest.exists():
            jobs.extend(read(dest))
            continue
        data=[]
        for delay in manifest["delays"]:
            for case in CASES:
                log=[]
                c=replay(cfg,case,delay,log)
                assert len(log)==64
                assert c["miss"]==sum(int(r.get("miss",0)) for r in log)
                if "sc_reached" in c:
                    assert c["sc_final_errors"]==c["miss"] and c["sc_reached"]==c["seen"]
                last=max([r["i"] for r in log if r.get("miss")]+[0])
                row=dict(profile=profile,case=case,delay=delay,exposures=64,seen=c["seen"],
                         misses=c["miss"],last_error=last,final16=sum(r["miss"] for r in log[-16:]),
                         after_loss=sum(r["miss"] for r in log[16:]) if case=="T" else None,
                         truncated=c["truncated"],allocations=c["tage_allocations"],
                         dropped=c["btq_dropped"],writes=c["tage_training_writes"],sc_writes=c["sc_writes"],
                         saved=c["sc_fixed"],harmed=c["sc_harmed"],retargets=c["exit_retargets"])
                data.append(row)
                if case in ("E","J","O","T","AF","AG","AH") and delay in (0,4):
                    atomic(base/"examples"/f"{profile}.{case}.{delay}.json",log)
        atomic(dest,data)
        jobs.extend(data)
    write_rows(base/"results.csv",jobs)
    print(len(jobs),"matched streams of 64 original requests. Reached lane counts vary after truncation.")


if __name__=="__main__":
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT)
    parser.add_argument("names",nargs="+")
    args=parser.parse_args()
    simulate(args.root,args.names)


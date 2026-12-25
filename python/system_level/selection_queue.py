"""Run ordered selection batches. Each plan is validated by the same global scheduler."""
import argparse
from datetime import datetime,timezone
from hashlib import sha256
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory

from .selection_study import main as execute, study


def frozen(root,label,workers):
    """Resume this local study's exact, trusted revision without replacing checkout files."""
    if Path(label).name!=label or label in (".",".."):
        raise ValueError("expected a single study label")
    plan=study.read(root/label/"plan.json")
    code=plan["code"]
    archive=root/"sources"/study.digest(code)
    here=Path(__file__).resolve().parent
    with TemporaryDirectory(dir=root) as tmp:
        # limited_records derives the build root from its own module path.
        sandbox=Path(tmp).resolve()
        target=sandbox/"python/system_level"
        target.mkdir(parents=True)
        (target/"__init__.py").touch()
        (target/"config").symlink_to(here/"config")
        (sandbox/"build").symlink_to(here.parents[1]/"build")
        for name,expected in code.items():
            assert name.endswith(".py") and Path(name).name==name
            source=(archive/name).read_bytes()
            if sha256(source).hexdigest()!=expected:
                raise ValueError("archived source changed: "+name)
            (target/name).write_bytes(source)
        command=[sys.executable,"-m","system_level.selection_study",str(root.resolve()),plan["stage"],label,
                 *plan["profiles"],"--workers",str(workers),"--seed",str(plan["seed"]),"--mode",plan["mode"],
                 "--work",*plan["windows"]]
        if plan["trace"]:
            command.extend(["--trace",*plan["trace"]])
        if "minsc_study.py" in code:
            # Minimum-storage batches have their own launch clock, parent
            # assertions and adaptive CPU admission. Preserve these on resume.
            batch=sandbox/"resume.queue"
            args=command[4:]
            del args[args.index("--workers"):args.index("--seed")]
            del args[args.index("--mode"):args.index("--work")]
            batch.write_text(shlex.join(args)+"\n")
            module = "metasc_study" if "metasc_study.py" in code else "minsc_study"
            command=[sys.executable,"-m","system_level."+module,str(root.resolve()),str(batch),
                     "--workers",str(workers)]
        subprocess.run(command,cwd=sandbox,env=dict(os.environ,PYTHONPATH=str(target.parent)),check=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("queues",type=Path,nargs="*")
    parser.add_argument("--frozen",nargs="+",default=[],metavar="LABEL",
                        help="resume trusted local checkpoints with the source saved in their plans")
    parser.add_argument("--workers",type=int,choices=range(1,7),default=5)
    args=parser.parse_args()
    if not __debug__ or not (args.queues or args.frozen):
        parser.error("provide a queue or saved labels, with assertions enabled")
    for label in args.frozen:
        frozen(args.root,label,args.workers)
    for path in args.queues:
        for line in path.read_text().splitlines():
            command=shlex.split(line,comments=True)
            if command:
                print(datetime.now(timezone.utc).isoformat(),path,command[1],flush=True)
                execute([str(args.root),*command,"--workers",str(args.workers)])

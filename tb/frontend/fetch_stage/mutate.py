#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Disposable integration mutations, adapted from existing PC/EJU/FM audits."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import shutil
import tempfile
import time
import yaml
from configuration import ROOT, configuration, fingerprint, write_manifest, sources, pc


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binary',type=Path,required=True)
    p.add_argument('--output',type=Path,default=Path('build/fetch-stage/mutation'))
    p.add_argument('--jobs',type=int,default=2)
    p.add_argument('--only',default='',help='comma-separated mutation names for a focused audit')
    args=p.parse_args()
    if args.jobs<1:p.error('jobs must be positive')
    binary=args.binary.resolve()
    frontend = ROOT/'rtl/frontend'
    files = {name: frontend/name for name in ('fetch_stage.sv', 'fetch_mem_if.sv')}
    files.update({name: frontend/'branch-pred'/name for name in (
        'bp_direction_table.sv', 'bp_gshare.sv', 'bp_l1.sv', 'fetch_prediction_unit.sv')})
    originals={name:path.read_bytes() for name,path in files.items()}
    config=configuration(); config['fingerprint']=fingerprint(config)
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/'FUSESOC_IGNORE').touch()
    root=Path(tempfile.mkdtemp(prefix='audit-',dir=args.output.resolve())); started=time.monotonic()
    def baseline(label):
        d=root/label
        with (root/(label+'.log')).open('w') as log:r=subprocess.run([str(binary),'--scenario=FE-T09','--seed=7','--log_level=LOG_LOW','--run_dir='+str(d)],stdout=log,stderr=subprocess.STDOUT)
        report=json.loads((d/'logs/report.json').read_text())
        return dict(exit_status=r.returncode,checks=report['field_checks'],errors=report['field_errors'],digest=report['stimulus_digest'])
    before=baseline('original-before')
    # All edits are applied to private copies. Count guards prevent accidental edits at changed sites.
    mutations=[
        ('lost-training','18','FE05','fetch_stage.sv','.train_i(target_train_i)',
         ".train_i('0)",1),
        ('wrong-integrated-initial','15','FE05','bp_gshare.sv',
         '.InitialState(Len5Cfg.BPU_INIT_C2B)', ".InitialState(2'b01)",1),
        ('invert-history','15','FE05','bp_gshare.sv','.taken_i,',
         ".taken_i(!taken_i),",1),
        ('wrong-btb-target','18','FE04','bp_l1.sv',"prediction_o[slot].offset = column.offset",
         "prediction_o[slot].offset = column.offset + 1'b1",1),
        ('ignore-advanced-direction','15','FE04','fetch_prediction_unit.sv',
         '(dir_valid_i[i] ? dir_taken_i[i] : steering_i.branch_taken[i])', 'steering_i.branch_taken[i]',1),
        ('current-predictions','05','FE06','fetch_mem_if.sv',
         "ans_reg_in.bundle_pc = {response_metadata[RequestBits-1:SlotBits], {BundleBits{1'b0}}};",
         "ans_reg_in.bundle_pc = {fetch_request_i[RequestBits-1:SlotBits], {BundleBits{1'b0}}};",1),
        ('wrong-eju-ready','25','FE10','fetch_stage.sv','.issue_ready_i      (spill_ready)',
         '.issue_ready_i      (issue_ready_i)',1),
        ('lost-ras-recovery','34','FE11','fetch_stage.sv','.restore_ras_i      (cfi_restart_i)',
         ".restore_ras_i      (1'b0)",1),
        ('lost-eju-metadata','30','FE12','fetch_stage.sv','.taken_i        (early_taken_mixer)',
         ".taken_i        ('0)",1),
        ('early-flush-drops-current-answer','46','FE14','fetch_stage.sv',
         '.valid_i(issue_valid),','.valid_i(issue_valid && !predecode_discard_younger),',1),
        ('drop-error','07','FM11','fetch_mem_if.sv','ans_reg_in.except_raised = response_result.except_raised;',
         "ans_reg_in.except_raised = '0;",1),
        ('wrong-fault-pc','07','FM11','fetch_mem_if.sv',"ans_reg_in.bundle_pc = {response_metadata[RequestBits-1:SlotBits], {BundleBits{1'b0}}};",
         "ans_reg_in.bundle_pc = {response_metadata[RequestBits-1:SlotBits], {BundleBits{1'b0}}} + 64'd4;",1),
    ]
    exclusions=[dict(mutation='early-flush-clears-output',
        reason='Feeding local redirect back into the output spill flush can create a combinational loop. '
               'The current-answer loss mutation tests premature discard without that loop.')]
    if args.only:
        selected=set(args.only.split(','))
        if not selected <= {m[0] for m in mutations}: p.error('unknown or configuration-excluded mutation name')
        exclusions += [dict(mutation=m[0],reason='not selected for this focused audit') for m in mutations if m[0] not in selected]
        mutations=[m for m in mutations if m[0] in selected]
    def run(mutation):
        label,scenario,req,file,old,new,count=mutation; d=root/label; d.mkdir()
        for name,data in originals.items():(d/name).write_bytes(data)
        text=originals[file].decode()
        if text.count(old)!=count:raise ValueError(f'{label}: expected {count} sites, found {text.count(old)}')
        (d/file).write_text(text.replace(old,new))
        staging=d/'source'
        for path in sources():
            dest=staging/path.relative_to(ROOT); dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(path,dest)
        for name,path in files.items():(staging/path.relative_to(ROOT)).write_bytes((d/name).read_bytes())
        (staging/'fusesoc.conf').write_text('[library.len5]\nlocation = .\nsync-type = local\n')
        core=staging/'tb/frontend/fetch_stage/fetch_stage_tb.core'; data=yaml.safe_load(core.read_text())
        # A compiler failure is never counted as a checked mutation detection.
        data['targets']['sim']['tools']['verilator']['verilator_options'] += ['-Wno-fatal','-j','1']
        core.write_text('CAPI=2:\n'+yaml.safe_dump({k:v for k,v in data.items() if k!='CAPI=2'},sort_keys=False))
        command=[os.environ.get('FUSESOC','fusesoc'),'run','--target','sim','--tool','verilator','--build-root',str(d/'model'),'--setup','--build','polito:len5:fetch-stage-tb','--MEM_DEPTH='+str(config['metadata_depth']),'--BOOT_PC_HI='+str(config['boot_pc'] >> 32),'--BOOT_PC_LO='+str(config['boot_pc'] & 0xffffffff)]
        command += pc.build_arguments('rtl')
        with (d/'build.log').open('w') as log:built=subprocess.run(command,cwd=staging,stdout=log,stderr=subprocess.STDOUT)
        result=dict(mutation=label,behavior=f'{old} -> {new}',requirement=req,scenario='FE-T'+scenario,build_status=built.returncode,artifacts=str(d))
        if built.returncode:
            result.update(status='not_executed_build_failed'); print('Test failed: mutation '+label+' did not compile',flush=True); return result
        executable=d/'model/sim-verilator/Vfetch_stage_tb'
        # Preserve normal source/config audit, with mutant provenance recorded separately here.
        write_manifest(executable.parent,config)
        (d/'compiled-variant.json').write_text(json.dumps(dict(production_fingerprint=config['fingerprint'],mutated_file=file,source_sha256=hashlib.sha256((d/file).read_bytes()).hexdigest(),source=str(d/file)),indent=2)+'\n')
        with (d/'console.log').open('w') as log:r=subprocess.run([str(executable),'--scenario=FE-T'+scenario,'--seed=7','--log_level=LOG_LOW','--run_dir='+str(d/'run')],stdout=log,stderr=subprocess.STDOUT)
        report_path=d/'run/logs/report.json'
        if not report_path.exists():
            result.update(status='invalid_execution',exit_status=r.returncode,reason='native execution produced no report; assertion/abort is not a checked mutation kill')
            print('Test failed: mutation '+label+' invalid execution (no report)',flush=True)
            return result
        report=json.loads(report_path.read_text())
        detected=r.returncode==1 and report['field_checks']>0 and report['field_errors']>0 and not report['environment_errors'] and not report['framework_errors']
        result.update(status='detected' if detected else 'survived' if not r.returncode else 'invalid_execution',exit_status=r.returncode,checks=report['field_checks'],mismatches=report['field_errors'],confirmed=report['confirmed_mismatches'],provisional=report['provisional_mismatches'],first_discrepancy=next(iter(report['discrepancies']),None),detected_requirements=sorted({x.get('requirement','') for x in report['discrepancies']}))
        print(('Test successfully passed' if detected else 'Test failed')+': mutation '+label+' '+result['status']+f' checks={report["field_checks"]} confirmed={report["confirmed_mismatches"]} provisional={report["provisional_mismatches"]}',flush=True)
        return result
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:results=list(pool.map(run,mutations))
    assert all(files[name].read_bytes()==data for name,data in originals.items()),'production DUT source changed'
    after=baseline('original-after'); passed=before==after and after['exit_status']==0 and all(r['status']=='detected' for r in results)
    summary=dict(status='passed' if passed else 'failed',config=config,seconds=time.monotonic()-started,mutations=results,
        compiled=sum(r['build_status']==0 for r in results),detected=sum(r['status']=='detected' for r in results),
        surviving=[r['mutation'] for r in results if r['status']=='survived'],exclusions=exclusions,
        original_before=before,original_after=after,baseline_identical=before==after,
        production_rtl_unchanged=True,source_sha256={name:hashlib.sha256(data).hexdigest() for name,data in originals.items()})
    (root/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print('Mutation evidence:',root/'summary.json')
    print('Test successfully passed: fetch_stage mutations' if passed else 'Test failed: fetch_stage mutations',flush=True)
    return 0 if passed else 1

if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception:
        print('Test failed: fetch_stage mutations',flush=True)
        raise

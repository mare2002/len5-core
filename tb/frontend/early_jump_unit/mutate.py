#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
"""Disposable RTL mutation audit adapted from pc_gen/mutate.py; real EJU and RAS."""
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
from configuration import ROOT, configuration, fingerprint, write_manifest, sources, pc_config


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binary',type=Path,required=True)
    p.add_argument('--output',type=Path,default=Path('build/early-jump/mutation'))
    p.add_argument('--jobs',type=int,default=2)
    p.add_argument('--only',default='',help='comma-separated mutation names for a focused audit')
    args=p.parse_args()
    if args.jobs<1:p.error('jobs must be positive')
    binary=args.binary.resolve()
    files={name:ROOT/'rtl/frontend/branch-pred'/name for name in ['fetch_prediction_unit.sv','bp_ras.sv']}
    originals={name:path.read_bytes() for name,path in files.items()}
    config=configuration(); config['fingerprint']=fingerprint(config)
    args.output.mkdir(parents=True,exist_ok=True)
    (args.output/'FUSESOC_IGNORE').touch()
    root=Path(tempfile.mkdtemp(prefix='audit-',dir=args.output.resolve())); started=time.monotonic()
    def baseline(label):
        d=root/label
        with (root/(label+'.log')).open('w') as log:r=subprocess.run([str(binary),'--scenario=all','--seed=7','--log_level=LOG_LOW','--run_dir='+str(d)],stdout=log,stderr=subprocess.STDOUT)
        report=json.loads((d/'logs/report.json').read_text())
        return dict(exit_status=r.returncode,checks=report['field_checks'],errors=report['field_errors'],digest=report['stimulus_digest'])
    before=baseline('original-before')
    # All edits are applied to private copies. Count guards prevent accidental edits at changed sites.
    mutations=[
        ('missed-jal','03','EJ01','fetch_prediction_unit.sv','instr_pkg::JAL:  decoded_kind = CF_JAL;',
         'instr_pkg::JAL:  decoded_kind = CF_NONE;',1),
        ('false-positive-call','06','EJ08','fetch_prediction_unit.sv','default:         decoded_kind = CF_NONE;',
         "default: decoded_kind = instr_i[i].i.rd == 5'd1 ? CF_JAL : CF_NONE;",1),
        ('wrong-immediate-sign','04','EJ03','fetch_prediction_unit.sv','selected_instr.j.imm20, selected_instr.j.imm19,',
         "1'b0, selected_instr.j.imm19,",1),
        ('wrong-lane-selection','11','EJ02','fetch_prediction_unit.sv',
         ".lines_i(exit_candidate)", ".lines_i({<<{exit_candidate}})",1),
        ('wrong-jal-base','03','EJ03','fetch_prediction_unit.sv',
         "add_base = selected ? selected_pc : bundle_pc_i;", "add_base = selected ? selected_pc + 64'd4 : bundle_pc_i;",1),
        ('predicted-call-not-pushed','14','RA02','fetch_prediction_unit.sv',
         'selected && !(direct && bad_target) ?', 'selected && !(direct && bad_target) && !(direct && steering_i.first_taken) ?',1),
        ('suppressed-return-not-popped','14','RA02','fetch_prediction_unit.sv',
         'selected && !(direct && bad_target) ?', 'selected && !(direct && bad_target) && !(indirect && use_ras && !changed) ?',1),
        ('redundant-return-correction','14','EJ05','fetch_prediction_unit.sv',
         'instr_valid_i && changed;', 'instr_valid_i && (changed || use_ras);',1),
        ('push-while-stalled','21','RA04','fetch_prediction_unit.sv',
         'instr_valid_i && issue_ready_i && action != RAS_NONE;', 'instr_valid_i && action != RAS_NONE;',1),
        ('wrong-confirmed-link','16','RA01','bp_ras.sv', 'address: restore_checkpoint_i.top,',
         "address: restore_checkpoint_i.top + 64'd4,",1),
        ('missing-restoration','19','RA08','bp_ras.sv',
         "valid: restore_checkpoint_i.top_valid && restore_checkpoint_i.count != '0,",
         "valid: restore_checkpoint_i.top_valid && restore_checkpoint_i.count == '0,",1),
        ('old-confirmation-restoration','20','RA10','bp_ras.sv',
         "assign restored_top = '{\n    address: restore_checkpoint_i.top,",
         "logic unused_saved_top;\n  assign unused_saved_top = ^restore_checkpoint_i.top;\n"
         "  assign restored_top = '{\n    address: cells_q[sp_q].address,",1),
        ('wrong-return-target','15','RA03','fetch_prediction_unit.sv',
         "assign ras_target = ras_top & ~addr_t'(1);",
         "assign ras_target = (ras_top & ~addr_t'(1)) + addr_t'(ILEN_BYTE);",1),
        ('silent-ordinary-push','07','EJ08','fetch_prediction_unit.sv',
         'assign action = selected && !(direct && bad_target) ? selected_action : RAS_NONE;',
         'assign action = selected && !(direct && bad_target) ? selected_action : RAS_PUSH;',1),
        ('missed-x5-push','03','EJ08','fetch_prediction_unit.sv', 'selected_instr.i.rd inside {RAS_LINK_REGS};',
         'selected_instr.i.rd == RAS_LINK_REGS[0];',1),
        ('wrong-metadata-target','14','EJ07','fetch_prediction_unit.sv',
         "indirect ? candidate_target[XLEN-1:ILEN_BIT_SUFF] : '0",
         "indirect ? candidate_target[XLEN-1:ILEN_BIT_SUFF] + 1'b1 : '0",1),
    ]
    exclusions=[]
    if config['bundle_instructions']==1:
        mutations=[m for m in mutations if m[0]!='wrong-lane-selection']
        exclusions.append(dict(mutation='wrong-lane-selection',reason='one lane: reverse priority is equivalent'))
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
        command=[os.environ.get('FUSESOC','fusesoc'),'run','--target','sim','--tool','verilator','--build-root',str(d/'model'),'--setup','--build','polito:len5:early-jump-tb']
        command += pc_config.build_arguments('rtl')
        with (d/'build.log').open('w') as log:built=subprocess.run(command,cwd=staging,stdout=log,stderr=subprocess.STDOUT)
        result=dict(mutation=label,behavior=f'{old} -> {new}',requirement=req,scenario='EJ-T'+scenario,build_status=built.returncode,artifacts=str(d))
        if built.returncode:
            result.update(status='not_executed_build_failed'); print('Test failed: mutation '+label+' did not compile',flush=True); return result
        executable=d/'model/sim-verilator/Vearly_jump_tb'
        # Preserve normal source/config audit, with mutant provenance recorded separately here.
        write_manifest(executable.parent,config)
        with (d/'console.log').open('w') as log:r=subprocess.run([str(executable),'--scenario=EJ-T'+scenario,'--seed=7','--log_level=LOG_LOW','--run_dir='+str(d/'run')],stdout=log,stderr=subprocess.STDOUT)
        report=json.loads((d/'run/logs/report.json').read_text())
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
    print('Test successfully passed: early_jump mutations' if passed else 'Test failed: early_jump mutations',flush=True)
    return 0 if passed else 1

if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception:
        print('Test failed: early_jump mutations',flush=True)
        raise

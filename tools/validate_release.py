"""Validate a release-only mirror with the frozen offline suite and rebuild tests."""
from pathlib import Path
import argparse,ast,csv,hashlib,importlib.util,json,shutil,subprocess,sys

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(cmd,cwd,log):
    with log.open('w',encoding='utf-8')as f:
        p=subprocess.run(cmd,cwd=cwd,stdout=f,stderr=subprocess.STDOUT,text=True)
    if p.returncode:raise RuntimeError(f'Validation failed; see {log.name}')
def main(root):
    work=root/'_build';work.mkdir(exist_ok=True);mirror=work/'validation_copy_2'
    if mirror.exists():raise SystemExit('Validation mirror already exists; retain it and choose a new run')
    mirror.mkdir();copied={}
    for folder in ['agents','api','auth','learner_model','retrieval','assessment','review']:
        for p in(root/folder).rglob('*'):
            if p.is_file():
                rel=p.relative_to(root);dest=mirror/rel;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,dest);copied[str(rel)]=sha(p)
    files=['eval/cost_ledger.py','eval/system_validation/integration_v1/run.py','eval/system_validation/integration_v1/contract.json','eval/system_validation/revision_v11/regression.py','PROJECT_STATUS.md','docs/deployment/access-model.md']
    for rel in files:
        p=root/rel;dest=mirror/rel;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,dest);copied[rel]=sha(p)
    syntax=0
    for p in root.rglob('*.py'):
        if any(x in{'_build','.git','__pycache__'}for x in p.relative_to(root).parts):continue
        compile(p.read_text(encoding='utf-8-sig'),str(p),'exec');syntax+=1
    run([sys.executable,'-B','-c',"import platform; platform.platform(); platform.win32_ver(); import runpy; runpy.run_path('eval/system_validation/integration_v1/run.py',run_name='__main__')"],mirror,work/(mirror.name+'_integration.log'))
    run([sys.executable,'-B','eval/system_validation/revision_v11/regression.py'],mirror,work/(mirror.name+'_additional.log'))
    artifact=sorted((mirror/'eval/system_validation/integration_v1/artifacts').glob('run_*'))[-1]
    end=json.loads((artifact/'END.json').read_text());results=json.loads((artifact/'results.json').read_text())
    assert end['counts']=={'passed':35,'failed':0,'harness_error':0},end['counts']
    assert end['source_unchanged'] and not end['network_and_path_violations']
    assert all(sha(root/rel)==h and sha(mirror/rel)==h for rel,h in copied.items())
    more=json.loads(sorted((mirror/'eval/system_validation/revision_v11/artifacts').glob('run_*/summary.json'))[-1].read_text())
    assert more['tests']==10 and more['failures']==more['errors']==0 and not more['guard_violations']
    # Rebuild positive/negative controls use invented text, never licensed passages.
    fixture=work/'rebuild_fixture';public=fixture/'public';(public/'data').mkdir(parents=True)
    text='An invented lantern examines one violet pebble.';bad=text+' synthetic-mutation';h=hashlib.sha256(text.encode()).hexdigest();hb=hashlib.sha256(bad.encode()).hexdigest()
    refs=[{'chunk_id':'toy-1','section':'Toy section','page':1,'sha256':h},{'chunk_id':'toy-1','section':'Toy section','page':1,'sha256':hb}]
    (public/'data/passage_references.json').write_text(json.dumps(refs));(public/'data/passage_locators.json').write_text(json.dumps({h:{'chunk_id':'toy-1','start':0,'end':len(text),'method':'exact'},hb:{'method':'requires_exact_local_mapping'}}))
    (public/'sample.json').write_text(json.dumps({'span':refs[0],'defect':refs[1],'embedded':'Before [PASSAGE:'+h+'] after.'}))
    (public/'sample.py').write_text("VALUE = '[PASSAGE:"+h+"]'\n")
    (fixture/'chunks.jsonl').write_text(json.dumps({'chunk_id':'toy-1','text':text})+'\n');(fixture/'map.jsonl').write_text(json.dumps({'sha256':hb,'text':bad})+'\n')
    rebuild=root/'scripts/rebuild_passages.py'
    p=subprocess.run([sys.executable,'-B',str(rebuild),'--release',str(public),'--chunks',str(fixture/'chunks.jsonl'),'--check-only'],capture_output=True,text=True)
    assert p.returncode!=0 and 'Unresolved hashes'in p.stderr
    output=fixture/'restored'
    run([sys.executable,'-B',str(rebuild),'--release',str(public),'--chunks',str(fixture/'chunks.jsonl'),'--passage-map',str(fixture/'map.jsonl'),'--output',str(output)],root,work/'rebuild_validation.log')
    restored=json.loads((output/'sample.json').read_text());assert restored['span']==text and restored['defect']==bad and restored['embedded']=='Before '+text+' after.'
    node=ast.parse((output/'sample.py').read_text());assert node.body[0].value.value==text
    (fixture/'bad_map.jsonl').write_text(json.dumps({'sha256':hb,'text':'wrong'})+'\n')
    p=subprocess.run([sys.executable,'-B',str(rebuild),'--release',str(public),'--passage-map',str(fixture/'bad_map.jsonl'),'--check-only'],capture_output=True,text=True)
    assert p.returncode!=0 and 'hash mismatch'in p.stderr
    # Compare full published-source arithmetic against the original-source report.
    original=json.loads((root/'reports/RETRIEVAL_LENIENT.json').read_text())['rows'];recomputed=json.loads((work/'recomputed/reports/RETRIEVAL_LENIENT.json').read_text())['rows'];assert original==recomputed
    original_cost=json.loads((root/'reports/COST_LATENCY.json').read_text())['rows'];recomputed_cost=json.loads((work/'recomputed/reports/COST_LATENCY.json').read_text())['rows'];assert original_cost==recomputed_cost
    summary={'release_copy_integration':end['counts'],'assertions_passed':sum(c['passed']for r in results for c in r['checks']),'assertions_executed':sum(len(r['checks'])for r in results),'additional_regressions':{'tests':10,'failures':0,'errors':0},'release_copy_source_unchanged_during_test':True,'guard_violations':[],'python_files_compiled':syntax,'rebuild_tests':['exact-span restoration','explicit local mapping for defective span','embedded marker restoration','Python literal round trip','unresolved-hash refusal','wrong-hash refusal'],'saved_cost_and_retrieval_arithmetic_reproduced_from_redacted_data':True,'model_calls':0,'paid_cost_usd':0,'test_artifacts':'_build/validation_copy (excluded from Git/public scans)','scope':'Synthetic SQLite fixtures and mock transport; not live graph/provider or production multi-worker verification.'}
    (root/'reports/RELEASE_VALIDATION.json').write_text(json.dumps(summary,indent=2),encoding='utf-8');print(json.dumps(summary,indent=2))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--release',type=Path,required=True);a=p.parse_args();main(a.release)

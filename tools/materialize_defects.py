"""Materialize the frozen seeded KG defect selections from authorized local records."""
from pathlib import Path
import argparse,ast,copy,csv,hashlib,importlib.util,json,random
from collections import Counter

def main(source,root):
    spec=importlib.util.spec_from_file_location('builder',root/'tools/prepare_release.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);m.Counter=Counter
    red=m.Redactor(m.jl(source/'data/chunks_pilot.jsonl'))
    red.refs={r['sha256']:r for r in m.load(root/'data/passage_references.json')};red.locators=m.load(root/'data/passage_locators.json')
    tree=ast.parse((source/'eval/system_validation/a2_integrity_challenge/run_challenge.py').read_text(encoding='utf-8-sig'))
    functions=[n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name.startswith('mutate_')]
    namespace={'Any':object};exec(compile(ast.Module(body=functions,type_ignores=[]),'frozen_mutators','exec'),namespace)
    passed=m.jl(source/'data/gate_passed.jsonl');nodes=[x for x in passed if x['_kind']=='node'];relations=[x for x in passed if x['_kind']=='relation']
    if any(isinstance(x.get('source_text_span'),dict)for x in passed):raise SystemExit('Rebuild authorized source passages first')
    ops=[('unknown_node_type','node','mutate_unknown_node_type'),('unknown_relation_type','relation','mutate_unknown_relation_type'),('missing_node_name','node','mutate_missing_name'),('missing_relation_endpoint','relation','mutate_missing_from'),('invalid_support_status','node','mutate_invalid_support'),('noninteger_page','node','mutate_noninteger_page'),('batch_unknown_chunk','node','mutate_unknown_chunk'),('confidence_outside_unit_interval','node','mutate_bad_confidence'),('empty_node_name','node','mutate_empty_name'),('gate_unknown_chunk','node','mutate_unknown_chunk'),('empty_source_span','node','mutate_empty_span'),('nonverbatim_source_span','node','mutate_nonverbatim'),('page_outside_chunk','node','mutate_bad_page'),('unknown_from_endpoint','relation','mutate_unknown_from'),('unknown_to_endpoint','relation','mutate_unknown_to')]
    rng=random.Random(20261025);saved=m.jl(source/'eval/system_validation/a2_integrity_challenge/artifacts/a2_trials.jsonl');materialized=[]
    for name,kind,fn in ops:
        pool=nodes if kind=='node'else relations
        for index,j in enumerate(rng.sample(range(len(pool)),20),1):
            record=copy.deepcopy(pool[j]);payload={k:v for k,v in record.items()if not k.startswith('_')}
            h=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            evidence=next(x for x in saved if x['operator']==name and x['trial']==index)
            assert evidence['source_record_hash']==h
            namespace[fn](record);materialized.append({**evidence,'record':red.value(record)})
    controls=[]
    for kind,pool in [('node',nodes),('relation',relations)]:
        for j in rng.sample(range(len(pool)),50):controls.append({'kind':kind,'expected':'valid_control','record':red.value(pool[j])})
    for name,rows in [('kg_defects',materialized),('valid_controls',controls)]:
        p=root/'data/defects'/f'{name}.jsonl';p.parent.mkdir(parents=True,exist_ok=True);p.write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n'for x in rows),encoding='utf-8')
    m.dump(root/'data/passage_references.json',list(red.refs.values()));m.dump(root/'data/passage_locators.json',red.locators)
    m.dump(root/'reports/DEFECT_SET_VERIFICATION.json',{'seed':20261025,'operators':15,'mutants':300,'controls':100,'source_trial_hashes_verified':300,'source':'eval/system_validation/a2_integrity_challenge/run_challenge.py; a2_trials.jsonl','materialization':'Exact seeded selections and original mutation functions; passages replaced by references.'})
    print('Materialized 300 verified defect records and 100 seeded valid controls.')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();main(a.source,a.out)

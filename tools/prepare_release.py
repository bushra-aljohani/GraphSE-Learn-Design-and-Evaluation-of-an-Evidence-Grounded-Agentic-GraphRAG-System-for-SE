"""Build a text-redacted public release from read-only source inputs."""
from __future__ import annotations
import argparse,ast,copy,csv,hashlib,json,re,sys,unicodedata
from pathlib import Path
from collections import defaultdict

PASSAGE_KEYS={'source_text_span','source_sentence','source_sentences','source_text','source_excerpt','source_excerpts','source_passage','source_passages','supporting_passage','supporting_passages','supporting_quote','support_quote','verbatim','quote','quotes','span','passage','passages','evidence_text','chunk_text','excerpt','excerpts','longest_verbatim_text'}
DROP_KEYS={'student_id','student_name','learner_id','session_id','email','phone','ip_address','client_ip','cookie','cookies','authorization','access_token','refresh_token','api_key','password','reviewer_name','reviewer_email','reviewer_full_name'}
WORD=re.compile(r"[\w]+(?:[-\u2019'][\w]+)*",re.UNICODE)

def sha(b):return hashlib.sha256(b).hexdigest()
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def jl(p):return[json.loads(x)for x in p.read_text(encoding='utf-8-sig').splitlines()if x.strip()]
def dump(p,v):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(v,indent=2,ensure_ascii=False),encoding='utf-8')
def tokens(s):return[(m.group().casefold(),m.start(),m.end())for m in WORD.finditer(unicodedata.normalize('NFKC',s))if not(m.group()in{'n','r','t'}and m.start()>0 and s[m.start()-1:m.start()]=='\\')]

class Redactor:
    def __init__(self,chunks):
        self.chunks={c['chunk_id']:c for c in chunks};self.index={};self.refs={};self.locators={};self.used=defaultdict(int)
        for c in chunks:
            ts=tokens(c['text'])
            for i in range(len(ts)-7):self.index.setdefault(tuple(t[0]for t in ts[i:i+8]),c['chunk_id'])
    def context(self,d,parent):
        result=dict(parent)
        for a,b in [('source_chunk_id','chunk_id'),('chunk_id','chunk_id'),('breadcrumb','section'),('section','section'),('page','page'),('page_start','page')]:
            if d.get(a) is not None and not isinstance(d[a],(list,dict)):result[b]=d[a]
        return result
    def reference(self,text,context,force_chunk=None):
        digest=sha(text.encode());cid=force_chunk or context.get('chunk_id')
        candidates=[]
        if cid in self.chunks:candidates.append(self.chunks[cid])
        candidates.extend(c for c in self.chunks.values()if c not in candidates)
        locator=None
        for c in candidates:
            start=c['text'].find(text)
            if start>=0:
                cid=c['chunk_id'];locator={'chunk_id':cid,'start':start,'end':start+len(text),'method':'exact'};break
        if locator is None:
            # Match normalized source text without serializing any source words.
            for c in candidates:
                norm=' '.join(unicodedata.normalize('NFKC',c['text']).replace('*','').split())
                target=' '.join(unicodedata.normalize('NFKC',text).replace('*','').split())
                if target and target in norm:
                    cid=c['chunk_id'];locator={'chunk_id':cid,'method':'normalized_search','normalized_sha256':sha(target.encode()),'target_length':len(target)};break
        c=self.chunks.get(cid,{})
        ref={'chunk_id':cid or 'unresolved','section':context.get('section')or c.get('breadcrumb')or 'not recorded','page':context.get('page')if context.get('page')is not None else c.get('page_start'),'sha256':digest}
        self.refs[digest]=ref
        self.locators.setdefault(digest,locator or {'chunk_id':cid or 'unresolved','method':'requires_exact_local_mapping'})
        return ref
    def text(self,text,context=None):
        context=context or {}
        # Embedded JSON is parsed so short evidence fields are also removed.
        stripped=text.strip()
        if len(stripped)>1 and stripped[0]in'{[':
            try:
                value=json.loads(stripped)
                if isinstance(value,(dict,list)):return json.dumps(self.value(value,context),ensure_ascii=False)
            except (ValueError,TypeError):pass
        text=re.sub(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', '[REDACTED_CONTACT]',text)
        text=re.sub(r'https?://[^\s\"\'<>]*(?:onrender\.com|supabase\.co|aura\.neo4j\.io)[^\s\"\'<>]*','[REDACTED_DEPLOYMENT]',text,flags=re.I)
        text=re.sub(r'neo4j\+s://[^\s\"\'<>]+','[REDACTED_DEPLOYMENT]',text)
        text=re.sub(r'[A-Za-z]:[\\/]Users[\\/][^\s\"\'<>]+','[LOCAL_PATH]',text)
        text=re.sub(r'\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{25,}|github_pat_[A-Za-z0-9_]{25,}|AKIA[A-Z0-9]{16})\b','[REDACTED_SECRET]',text)
        norm=unicodedata.normalize('NFKC',text)
        ts=tokens(norm);matches=[]
        for i in range(len(ts)-7):
            cid=self.index.get(tuple(t[0]for t in ts[i:i+8]))
            if cid:matches.append((ts[i][1],ts[i+7][2],cid))
        if not matches:return text
        merged=[]
        for start,end,cid in matches:
            if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(end,merged[-1][1]),merged[-1][2])
            else:merged.append((start,end,cid))
        for start,end,cid in reversed(merged):
            ref=self.reference(norm[start:end],context,cid)
            norm=norm[:start]+'[PASSAGE:'+ref['sha256']+']'+norm[end:]
        self.used['embedded_fragments']+=len(merged)
        return norm
    def value(self,value,context=None,key=None,parent=None):
        context=context or {}
        if isinstance(value,dict):
            if set(value)=={'chunk_id','section','page','sha256'}:return value
            here=self.context(value,context);result={}
            for k,v in value.items():
                if k.lower()in DROP_KEYS:continue
                if k.lower()in{'reviewer_id','rater_id','annotator_id'}and v is not None:
                    result[k]='Rater_'+sha(str(v).encode())[:8];continue
                if isinstance(v,str)and(k.lower()in PASSAGE_KEYS or(k=='text'and any(x in value for x in ['chunk_id','source_chunk_id','source_id','sentence_id']))):
                    result[k]=self.reference(v,here);self.used['passage_fields']+=1
                else:result[k]=self.value(v,here,k,value)
            return result
        if isinstance(value,list):return[self.value(x,context,key,parent)for x in value]
        if isinstance(value,str):return self.text(value,context)
        return value

class StringTransformer(ast.NodeTransformer):
    def __init__(self,redactor):self.redactor=redactor
    def visit_Constant(self,node):
        if isinstance(node.value,str):node.value=self.redactor.text(node.value)
        return node

def main(source,revision,out):
    red=Redactor(jl(source/'data/chunks_pilot.jsonl'));v11=revision/'v1.1'
    manifest=[];selected={}
    def add(src,rel=None):
        if src.is_file():selected[rel or src.relative_to(source).as_posix()]=src
    for folder in ['agents','api','auth','learner_model','retrieval','ingestion']:
        for p in(v11/folder).rglob('*.py'):add(p,p.relative_to(v11).as_posix())
    # Assessment algorithms/rubrics only; no bank, participant or deployment files.
    for p in(v11/'assessment').glob('*'):
        if p.suffix in{'.py','.json'}:add(p,p.relative_to(v11).as_posix())
    for p in(v11/'tests').glob('test_*.py'):add(p,p.relative_to(v11).as_posix())
    for p in(v11/'web/src').rglob('*'):
        if p.suffix in{'.js','.jsx','.css','.svg','.json'}:add(p,p.relative_to(v11).as_posix())
    for name in ['web/package.json','web/package-lock.json','web/index.html','web/vite.config.js','requirements.txt','graph/se_kg_schema.json']:
        add(v11/name,name)
    for folder in ['eval/retrieval_testset','eval/system_validation/a1_knowledge_integrity','eval/system_validation/a2_integrity_challenge','eval/system_validation/a3_retrieval','eval/system_validation/a4_tutor']:
        for p in(source/folder).glob('*.py'):add(p)
    add(source/'eval/cost_ledger.py')
    for folder in ['eval/system_validation/integration_v1','eval/system_validation/revision_v11']:
        for p in(v11/folder).glob('*'):
            if p.suffix in{'.py','.json'}:add(p,p.relative_to(v11).as_posix())
    scripts=['bkt_threshold_study.py','generate_cypher.py','generate_layer_b_cypher.py','generate_structural_cypher.py','load_graph.py','load_layer_b.py','recover_gate_rejections.py','analyze_mcq_ratings.py','run_ecd_research_batch.py','export_ecd_research_run.py','build_heldout_partition.py','gate_audit.py','check_evidence_parity.py','run_ecd_defect_test.py','run_ecd_defect_test_v3.py','build_ecd_reference_specs.py','validate_assessment_foundation.py','run_pilot_pipeline.py','run_parser_bakeoff.py','select_bakeoff_pages.py']
    for n in scripts:add(source/'scripts'/n)
    for n in ['swebok_structure.json','chunks_pilot.jsonl','extracted_raw.jsonl','gate_passed.jsonl','gate_rejected.jsonl','canonical_nodes.jsonl','canonical_relations.jsonl','judge_passed.jsonl','judge_rejected.jsonl','approved_for_neo4j.jsonl','structural_edges.jsonl']:
        add(source/'data'/n)
    # Do not distribute pending-review queues or private expert-audit material.
    for folder in ['eval/system_validation/a1_knowledge_integrity/artifacts','eval/system_validation/a2_integrity_challenge/artifacts']:
        for p in(source/folder).iterdir():
            if p.suffix in{'.json','.jsonl'}:add(p)
    retrieval=source/'eval/retrieval_testset/artifacts/v2_a10_pilot'
    for n in ['queries.json','runs.json','frozen_config.json','snapshot.json','results.json','costs.json','development_selection.json','embedding_manifest.json','completed_manifest.json','heldout.started.json','per_query_diagnostics.csv']:
        add(retrieval/n)
    tutors=source/'eval/system_validation/a4_tutor/artifacts'
    for folder,names in {'t0':['benchmark_manifest.json','freeze_manifest.json','judge_manifest.json'],'t1':['outputs.jsonl','trace.jsonl','results.json'],'t2_run_20261027':['trace.jsonl','judgments.jsonl','panel_aggregate.sealed.json','run_manifest.json'],'t3_human_20261027':['agreement.csv','human_joined_results.csv','panel_case_results.csv','human_review_20_complete_labels.locked.csv']}.items():
        for n in names:add(tutors/folder/n)
    for run in ['heldout-v1-ecd-smoke','heldout-v1-ecd','heldout-v1-legacy-smoke','heldout-v1-legacy']:
        for n in ['export.json','results.jsonl','summary.json','metrics.json']:add(source/'assessment/ecd_research'/run/n)
    review=source/'assessment/ecd_research/heldout-v1-review'
    for n in ['preregistration.json','merge_record.json','review_blind.jsonl']:add(review/n)
    for n in ['phase1_items.jsonl','phase2_context.jsonl','phase3_key.jsonl','abstentions.jsonl']:add(review/'review_pack'/n)
    for p in(review/'distribution/_received').glob('*.csv'):add(p)
    for p in(source/'eval/mcq_heldout_analysis').glob('*.csv'):add(p)
    for n in ['run_record.json']:add(source/'eval/bkt_threshold_study'/n)
    for p in(source/'eval/bkt_threshold_study/tables').glob('*.csv'):add(p)
    for n in ['FILTERING_FUNNEL.md','FILTERING_FUNNEL.csv','kg_audit_recomputed.json','V1_1_CASE_COMPARISON.csv','V1_1_REQUIREMENT_COVERAGE.csv','V1_1_REGRESSION_SUMMARY.json','V1_1_REGRESSION_REPORT.md']:
        add(revision/n,'reports/'+n)
    accepted=v11/'eval/system_validation/integration_v1/artifacts/run_20261211_191653'
    for n in ['results.json','END.json','manifest.json','traceability.csv']:
        add(accepted/n,'eval/system_validation/integration_v1/artifacts/v1_1_accepted/'+n)
    for p in(v11/'eval/system_validation/revision_v11/artifacts').glob('run_*/summary.json'):
        add(p,'eval/system_validation/revision_v11/artifacts/accepted/summary.json')
    for rel,src in sorted(selected.items()):
        assert not any(x in rel.lower()for x in ['private','.env','.db','.bundle','deployment','_received/student'])
        dest=out/rel;dest.parent.mkdir(parents=True,exist_ok=True)
        raw=src.read_text(encoding='utf-8-sig')
        try:
            if dest.suffix=='.json':clean=json.dumps(red.value(json.loads(raw)),indent=2,ensure_ascii=False)+'\n'
            elif dest.suffix=='.jsonl':clean=''.join(json.dumps(red.value(json.loads(line)),ensure_ascii=False)+'\n'for line in raw.splitlines()if line.strip())
            elif dest.suffix=='.csv':
                rows=list(csv.DictReader(raw.splitlines()));headers=list(rows[0])if rows else next(csv.reader(raw.splitlines()),[])
                headers=[h for h in headers if h.lower()not in DROP_KEYS]
                rows=[red.value(row)for row in rows]
                with dest.open('w',encoding='utf-8',newline='')as f:
                    writer=csv.DictWriter(f,fieldnames=headers,extrasaction='ignore');writer.writeheader();writer.writerows([{k:json.dumps(v,ensure_ascii=False)if isinstance(v,(dict,list))else v for k,v in row.items()}for row in rows])
                clean=None
            elif dest.suffix=='.py':
                tree=ast.parse(raw);tree=StringTransformer(red).visit(tree);ast.fix_missing_locations(tree)
                clean=ast.unparse(tree)+'\n';ast.parse(clean)
            else:clean=red.text(raw)
            if clean is not None:dest.write_text(clean,encoding='utf-8')
        except Exception as exc:raise RuntimeError(f'{rel}: {type(exc).__name__}: {exc}')from exc
        manifest.append({'release_path':rel,'source_path':src.relative_to(source).as_posix()if src.is_relative_to(source)else src.name,'source_sha256':sha(src.read_bytes()),'release_sha256':sha(dest.read_bytes()),'transform':'structured passage references; embedded source fragments; contact/deployment redaction; Python AST string transformation (comments omitted)'})
    dump(out/'data/passage_references.json',list(red.refs.values()))
    dump(out/'data/passage_locators.json',red.locators)
    dump(out/'reports/RELEASE_SOURCE_MANIFEST.json',manifest)
    dump(out/'reports/REDACTION_SUMMARY.json',{'copied_files':len(manifest),'passage_references':len(red.refs),'replacements':dict(red.used),'locator_methods':dict(Counter(v['method']for v in red.locators.values())),'scope':'Source-derived passage fields are four-field references. Embedded source fragments use PASSAGE hash tokens resolving to the same registry. No source text is included in the registry or locators. Exact private mappings can be supplied for rejected/defect strings that cannot be recovered from corpus chunks alone.'})
    print(json.dumps({'files':len(manifest),'references':len(red.refs),'replacements':dict(red.used),'locators':dict(Counter(v['method']for v in red.locators.values()))},indent=2))

if __name__=='__main__':
    from collections import Counter
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--revision',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();main(a.source,a.revision,a.out)

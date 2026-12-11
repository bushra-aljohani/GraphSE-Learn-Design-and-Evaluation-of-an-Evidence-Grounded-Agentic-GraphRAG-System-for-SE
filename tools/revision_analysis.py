"""Offline revision analyses from saved records. Never calls a model or service."""
from pathlib import Path
import argparse,ast,csv,hashlib,json,statistics,re
from collections import Counter,defaultdict

def load(p):return json.loads(p.read_text(encoding='utf-8'))
def jsonl(p):return [json.loads(s)for s in p.read_text(encoding='utf-8').splitlines()if s.strip()]
def write(p,x):p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(x,indent=2,ensure_ascii=False),encoding='utf-8')
def csvout(p,rows):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('w',encoding='utf-8',newline='')as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def aggregate(component,rows,source,latency='latency_ms'):
    vals=[float(x[latency])for x in rows if x.get(latency) not in [None,'']]
    return dict(component=component,calls=len(rows),input_tokens=sum(int(x.get('input_tokens')or 0)for x in rows),output_tokens=sum(int(x.get('output_tokens')or 0)for x in rows),cost_usd=round(sum(float(x.get('cost_usd')or 0)for x in rows),8),cost_missing_calls=sum(x.get('cost_usd')in[None,'']for x in rows),median_latency_ms=round(statistics.median(vals),3)if vals else None,latency_recorded_calls=len(vals),models='; '.join(sorted({str(x.get('model'))for x in rows if x.get('model')})),source=source)

def main(source,out):
    out.mkdir(parents=True,exist_ok=True)
    report=out/'reports';report.mkdir(exist_ok=True)
    with(source/'data/cost_ledger.csv').open(encoding='utf-8-sig',newline='')as f:ledger=list(csv.DictReader(f))
    costs=[];evidence=[]
    for name,steps in [('Extraction - initial',['extract']),('Extraction - topic additions',['extract_topic_relations']),('Evidence Judge - initial plus recovery',['judge','recover_gate_rejections.judge']),('Evidence Judge - topic additions',['judge_topic_relations'])]:
        selected=[x for x in ledger if x['step']in steps]
        costs.append(aggregate(name,selected,'data/cost_ledger.csv; step='+','.join(steps)))
        evidence.extend(dict(component=name,**{k:x.get(k)for k in ['timestamp','provider','model','step','input_tokens','output_tokens','cost_usd','latency_ms','error']})for x in selected)
    base=source/'eval/system_validation/a4_tutor/artifacts'
    t1=[x for x in jsonl(base/'t1/trace.jsonl')if x['event']=='attempt_logged']
    costs.append(aggregate('Tutor evaluation T1',t1,'eval/system_validation/a4_tutor/artifacts/t1/trace.jsonl; event=attempt_logged'))
    assert len(t1)==126 and abs(sum(float(x['cost_usd'])for x in t1)-.696878)<1e-8
    t2=[]
    for x in jsonl(base/'t2_run_20261027/trace.jsonl'):
        if x['event']!='response_received':continue
        u=x['raw_response'].get('usage')or{}
        t2.append(dict(input_tokens=u.get('prompt_tokens',0),output_tokens=u.get('completion_tokens',0),cost_usd=x['cost_usd'],latency_ms=x['latency_ms'],model=x['raw_response'].get('model'),judge=x['judge']))
    costs.append(aggregate('Judge panel T2',t2,'eval/system_validation/a4_tutor/artifacts/t2_run_20261027/trace.jsonl; event=response_received'))
    assert len(t2)==288
    for judge in sorted({x['judge']for x in t2}):costs.append(aggregate('T2 - '+judge,[x for x in t2 if x['judge']==judge],'T2 trace; per-family breakdown (included in T2 total)'))
    stage_rows=defaultdict(list);arm_concepts=Counter()
    mcq_runs=['heldout-v1-ecd-smoke','heldout-v1-ecd','heldout-v1-legacy-smoke','heldout-v1-legacy']
    for run in mcq_runs:
        data=load(source/f'assessment/ecd_research/{run}/export.json')
        arm='ECD'if '-ecd'in run else 'direct'
        arm_concepts[arm]+=len(data)
        for item in data:
            for attempt in item.get('attempts',[]):
                if attempt.get('model') and attempt.get('input_tokens') is not None:
                    attempt=dict(attempt);attempt['latency_ms']=attempt.get('provider_latency_ms')
                    stage_rows[(arm,attempt.get('stage')or'item')].append(attempt)
    for(arm,stage),rows in sorted(stage_rows.items()):
        costs.append(aggregate(('Item judge'if stage=='judge'else'MCQ generation')+' - '+arm+'/'+stage,rows,'assessment/ecd_research/{'+','.join(mcq_runs)+'}/export.json; attempts stage='+stage))
    assert arm_concepts=={'ECD':77,'direct':77},arm_concepts
    write(report/'COST_LATENCY.json',{'rows':costs,'mcq_concepts':dict(arm_concepts),'cost_basis':'Saved local token-rate estimates or frozen panel tariffs; not provider invoices. No new calls. Calls count provider attempts, including repairs. Extraction/Evidence Judge latency was not recorded; null is not zero. T1 latency is the saved attempt elapsed time; MCQ latency is provider elapsed time. T2 rows include smoke within 96x3, not an additional sample.','scope':'Component-specific frozen runs; not the complete development ledger. Nested T2 rows are breakdowns, not additive to the T2 total.'})
    csvout(report/'COST_LATENCY.csv',costs);csvout(report/'KG_COST_CALLS.csv',evidence)
    md='# Cost and latency from saved logs\n\nProvider attempts include repairs. Amounts are logged estimates, not invoices. Missing latency is reported as not recorded. No new model calls.\n\n| Component | Calls | Input tokens | Output tokens | USD | Median ms (recorded n) |\n|---|---:|---:|---:|---:|---:|\n'
    for x in costs:md+=f"| {x['component']} | {x['calls']} | {x['input_tokens']} | {x['output_tokens']} | {x['cost_usd']:.6f} | {x['median_latency_ms'] if x['median_latency_ms'] is not None else 'not recorded'} ({x['latency_recorded_calls']}) |\n"
    md+='\nMCQ scope reconciles to 77 concepts per arm: the saved review merge includes one smoke concept plus 76 batch concepts in each arm (`assessment/ecd_research/heldout-v1-review/merge_record.json`). The 25-item expert subset is not the generation-cost denominator. T2 family rows are included in the T2 total.\n\nExact source paths are in COST_LATENCY.csv. The initial extraction ledger has 141 calls; the initial Evidence Judge has 1,044 plus three recovery calls, matching 1,047 recorded span/relation verdicts. Topic-level additions are separate rows.\n'
    (report/'COST_LATENCY.md').write_text(md,encoding='utf-8')
    # One-hop lenient relevance, using saved rankings without reranking.
    folder=source/'eval/retrieval_testset/artifacts/v2_a10_pilot'
    queries=[q for q in load(folder/'queries.json')if q['in_scope']];runs=load(folder/'runs.json');assert len(queries)==24
    approved=jsonl(source/'data/approved_for_neo4j.jsonl');ids={x['canonical_id']for x in approved if 'canonical_id'in x}
    semantic={}
    for x in approved:
        if 'from_canonical_id'in x and x['from_canonical_id']in ids and x['to_canonical_id']in ids:
            semantic[(x['type'],x['from_canonical_id'],x['to_canonical_id'],x.get('page'),json.dumps(x.get('source_text_span'),sort_keys=True))]=x
    edges=list(semantic.values());assert len(edges)==85
    structures=jsonl(source/'data/structural_edges.jsonl');assert len(structures)==2733
    summaries=[];details=[]
    for variant,population in [('strict',[]),('semantic_1hop',edges),('any_1hop',edges+structures)]:
        neighbors=defaultdict(set)
        for edge in population:
            a,b=edge['from_canonical_id'],edge['to_canonical_id'];neighbors[a].add(b);neighbors[b].add(a)
        for method,rankings in runs.items():
            vals=[]
            for q in queries:
                gold=set(q['concept_ids']);relevant=set(gold)
                for g in gold:relevant.update(neighbors[g])
                ranking=[str(x[0])if isinstance(x,(list,tuple))else str(x.get('concept_id')or x.get('id'))for x in rankings[q['query_id']]]
                ranks=[i for i,c in enumerate(ranking,1)if c in relevant]
                first=min(ranks)if ranks else None
                hit=int(first is not None and first<=5);rr=1/first if first else 0
                expanded_recall=len(set(ranking[:5])&relevant)/len(relevant)
                vals.append((hit,rr,expanded_recall))
                details.append(dict(variant=variant,method=method,query_id=q['query_id'],relevant_concepts=len(relevant),first_relevant_rank=first,hit_at_5=hit,reciprocal_rank=rr,expanded_set_recall_at_5=expanded_recall))
            summaries.append(dict(variant=variant,method=method,n=24,top5_hits=sum(v[0]for v in vals),recall_at_5=sum(v[0]for v in vals)/24,mrr=sum(v[1]for v in vals)/24,expanded_set_recall_at_5=sum(v[2]for v in vals)/24))
    csvout(report/'RETRIEVAL_LENIENT.csv',summaries);csvout(report/'RETRIEVAL_LENIENT_PER_QUERY.csv',details)
    write(report/'RETRIEVAL_LENIENT.json',{'rows':summaries,'protocol':'Post-hoc sensitivity analysis. Undirected one-hop adjacency, matching the engine traversal convention. Gold remains relevant; rankings and queries unchanged. The manuscript single-target Recall@5 is extended as hit@5 (any expanded relevant concept). Expanded-set recall with a set-size denominator is also reported explicitly, not conflated with hit@5. Semantic edges are the 85 accepted RELATED_TO/IMPROVES edges; any edge additionally includes 2733 CO_LOCATED/SEQUENCE_PRECEDES edges. No provenance/hierarchy-store edges introduce non-concept targets. MRR uses first expanded relevant concept anywhere in the saved ranking.','inputs':{'queries':'eval/retrieval_testset/artifacts/v2_a10_pilot/queries.json','rankings':'eval/retrieval_testset/artifacts/v2_a10_pilot/runs.json','semantic':'data/approved_for_neo4j.jsonl','structural':'data/structural_edges.jsonl'}})
    md='# Saved-ranking lenient retrieval sensitivity analysis\n\nPost-hoc; no reranking or model calls. Relevance is gold plus undirected one-hop concept neighbors. Recall@5 below is any-hit coverage, extending the paper\'s single-target measure. Expanded-set recall is separately available in the CSV. Any-edge expansion is a lenient navigation criterion, not proof of semantic equivalence.\n\n| Variant | Method | n | Hits@5 | Recall@5 | MRR |\n|---|---|---:|---:|---:|---:|\n'
    for x in summaries:md+=f"| {x['variant']} | {x['method']} | 24 | {x['top5_hits']} | {x['recall_at_5']:.6f} | {x['mrr']:.6f} |\n"
    md+='\nSources and conventions: RETRIEVAL_LENIENT.json. Per-query values: RETRIEVAL_LENIENT_PER_QUERY.csv. Graph-only method is stored as hybrid; RRF is the separate lexical-semantic fusion method.\n'
    (report/'RETRIEVAL_LENIENT.md').write_text(md,encoding='utf-8')
    # Appendix records observed IDs separately from defaults.
    model_info={'embedding':{'model':'text-embedding-3-small','dimensions':1536,'source':'eval/retrieval_testset/artifacts/v2_a10_pilot/snapshot.json','limitation':'Snapshot verifies configured query model/dimension; stored vectors lack per-vector model IDs, so original creation model cannot be proven from dimensions alone.'},'extraction':{'logged_model':sorted({x['model']for x in ledger if x['step']=='extract'}),'temperature':'omitted in request; provider default, not explicitly pinned','response_format':'strict json_schema','source':'ingestion/extract_concepts.py:157-181'},'evidence_judge':{'logged_model':sorted({x['model']for x in ledger if x['step']=='judge'}),'temperature':'omitted in request; provider default, not explicitly pinned','response_format':'json_object','source':'ingestion/judge_pass.py:60-72'},'graph_retriever':{'top_k':3,'min_score':.40,'max_hops':2,'max_nodes':30,'relevance_threshold':.40,'semantic_weight':1.0,'structural_weight':.6,'hop_decay':.7,'ranking':'cosine_query_relevance * best_incident_edge_weight * hop_decay**hop; seeds exempt from neighbor relevance filter','source':'retrieval/engine.py:130-142,248-346'},'rrf':{'depth':20,'k':10,'source':'eval/retrieval_testset/artifacts/v2_a10_pilot/frozen_config.json'},'tutor':load(base/'t0/benchmark_manifest.json')['tutor'],'t2_models':load(base/'t2_run_20261027/run_manifest.json')['models'],'mcq':{'generator':'gpt-4o-2024-08-06','item_temperature':.2,'spec_temperature':.2,'judge':'deepseek-flash','judge_temperature':0,'thinking':'disabled for v4','max_rewrites':3,'source':'agents/mcq_agent.py ProviderCall definitions; agents/item_judge_agent.py ECD_JUDGE_SETTINGS; heldout exports record returned model per attempt'}}
    inventory=[]
    for folder in ['ingestion','agents','assessment','eval/system_validation/a4_tutor']:
        for p in sorted((source/folder).glob('*.py')):
            try:tree=ast.parse(p.read_text(encoding='utf-8'))
            except SyntaxError:continue
            for node in tree.body:
                targets=node.targets if isinstance(node,ast.Assign)else[node.target]if isinstance(node,ast.AnnAssign)else[]
                for t in targets:
                    if isinstance(t,ast.Name)and any(x in t.id for x in ['PROMPT','SYSTEM','SCHEMA']):
                        inventory.append({'path':p.relative_to(source).as_posix(),'line':node.lineno,'symbol':t.id,'kind':'schema'if 'SCHEMA'in t.id else'prompt'})
    model_info['prompt_and_schema_inventory']=inventory
    write(report/'APPENDIX_A.json',model_info);csvout(report/'PROMPT_SCHEMA_PATHS.csv',inventory)
    md='# Appendix A — reproducibility configuration\n\nAll values come from saved logs/manifests or source defaults; no current-provider lookup or new model call is used.\n\n- Embeddings: `text-embedding-3-small`, 1,536 dimensions. Per-vector original model provenance is not stored.\n- Extraction: logged `gpt-4o-2024-08-06`; strict JSON schema; temperature omitted, therefore not explicitly pinned.\n- Original Evidence Judge: logged `deepseek-chat`; JSON object; temperature omitted. This alias must not be retrospectively renamed to the panel model.\n- T2 DeepSeek Flash: requested `deepseek-flash`; the saved contract documents revision `DeepSeek-V4.1-Flash-1017`; temperature 0 and thinking disabled. This documented revision is not a guarantee of an immutable provider snapshot.\n- T2 Gemini: `google/gemini-2.5-flash`, Google AI Studio pinned, temperature 0, reasoning disabled. Claude: `anthropic/claude-haiku-5.5`, Anthropic pinned, temperature omitted (`null`), reasoning disabled. Provider fallback disabled by the runner.\n- Tutor T1: `gpt-4o-2024-08-06`; temperature 0.1 initially, 0 on repairs; JSON object; at most three attempts; no-evidence branch makes no model call. Initial lesson agent uses a separately defined `LESSON_TEMPERATURE`; see prompt inventory and code.\n- Graph retriever defaults: top-k seeds 3, minimum score 0.40, 2 hops, maximum selected nodes 30, neighbor relevance threshold 0.40; semantic weight 1.0, structural weight 0.6, hop decay 0.7. Score = cosine relevance × best incident edge weight × decay^hop. These are seed/expansion settings, distinct from reporting Recall@5.\n- Research RRF: top 20 from each component, fusion constant 10, fixed before the final 24-query test.\n- MCQ generation: `gpt-4o-2024-08-06`, temperature 0.2; v4 item judge requested `deepseek-flash`, temperature 0, thinking disabled. Direct and ECD settings are separate ProviderCall definitions.\n- BKT simulation seed: 20261019; 10,000 simulated learners per scenario, 30 opportunities. Integration suite seed: 20261028.\n\nSee APPENDIX_A.json for exact saved component settings and source references; PROMPT_SCHEMA_PATHS.csv lists every identified prompt/schema path, symbol and source line. Prompts are embedded in the listed Python files; they are not falsely described as separate external prompt files.\n'
    (report/'APPENDIX_A.md').write_text(md,encoding='utf-8')
    print(json.dumps({'cost_components':len(costs),'lenient_rows':summaries,'prompt_schema_symbols':len(inventory),'mcq_concepts':dict(arm_concepts)},indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();main(a.source,a.out)

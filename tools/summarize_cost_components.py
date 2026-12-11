"""Summarize six requested cost components; retain per-stage breakdowns."""
import argparse,csv,json,statistics
from pathlib import Path

def main(root):
 report=root/'reports';detail=json.loads((report/'COST_LATENCY.json').read_text())
 rows=detail['rows'];totals=[]
 def combine(name,selected,latencies):
  return {'component':name,'calls':sum(x['calls']for x in selected),'input_tokens':sum(x['input_tokens']for x in selected),'output_tokens':sum(x['output_tokens']for x in selected),'cost_usd':round(sum(x['cost_usd']for x in selected),8),'median_latency_ms':round(statistics.median(latencies),3)if latencies else None,'latency_recorded_calls':len(latencies),'scope':'; '.join(x['component']for x in selected)}
 totals.append(combine('Extraction',[x for x in rows if x['component'].startswith('Extraction -')],[]))
 totals.append(combine('Evidence Judge',[x for x in rows if x['component'].startswith('Evidence Judge -')],[]))
 for name in ['Tutor evaluation T1','Judge panel T2']:
  totals.append(dict(next(x for x in rows if x['component']==name)))
 writer_latencies=[]
 for run in ['heldout-v1-ecd-smoke','heldout-v1-ecd','heldout-v1-legacy-smoke','heldout-v1-legacy']:
  for item in json.loads((root/'assessment/ecd_research'/run/'export.json').read_text()):
   for a in item.get('attempts',[]):
    if a.get('model')and a.get('stage')!='judge'and a.get('provider_latency_ms')is not None:writer_latencies.append(a['provider_latency_ms'])
 totals.append(combine('MCQ generation',[x for x in rows if x['component'].startswith('MCQ generation -')],writer_latencies))
 totals.append(dict(next(x for x in rows if x['component'].startswith('Item judge -'))))
 for name,records in [('COST_LATENCY_BREAKDOWN.csv',rows),('COST_LATENCY.csv',totals)]:
  headers=list(dict.fromkeys(k for x in records for k in x))
  with(report/name).open('w',encoding='utf-8',newline='')as f:
   w=csv.DictWriter(f,fieldnames=headers);w.writeheader();w.writerows(records)
 detail['component_totals']=totals;detail['total_cost_excluding_nested_breakdowns_usd']=round(sum(x['cost_usd']for x in totals),8)
 (report/'COST_LATENCY.json').write_text(json.dumps(detail,indent=2),encoding='utf-8')
 md='# Cost and latency from saved logs\n\nInitial, recovery and topic-addition calls are included in extraction/judge totals. MCQ generation includes direct authoring and ECD specification/item calls over 77 concepts per arm (one smoke plus 76 batch concepts). Provider attempts include repairs. Figures are saved estimates, not invoices. No new model calls.\n\n| Component | Calls | Input tokens | Output tokens | USD | Median latency ms |\n|---|---:|---:|---:|---:|---:|\n'
 for x in totals:md+=f"| {x['component']} | {x['calls']} | {x['input_tokens']} | {x['output_tokens']} | {x['cost_usd']:.6f} | {x['median_latency_ms'] if x['median_latency_ms'] is not None else 'not recorded'} |\n"
 md+='\nTotal recorded estimate: $'+str(detail['total_cost_excluding_nested_breakdowns_usd'])+'. Extraction and original Evidence Judge latency was not recorded. T1 latency is the saved attempt elapsed time; MCQ uses provider elapsed time. COST_LATENCY_BREAKDOWN.csv retains per-stage/family totals and exact source paths. T2-family breakdowns are included in the panel total, not added again.\n'
 (report/'COST_LATENCY.md').write_text(md,encoding='utf-8');print(json.dumps({'components':len(totals),'calls':sum(x['calls']for x in totals),'total_cost_usd':detail['total_cost_excluding_nested_breakdowns_usd']},indent=2))
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--release',type=Path,required=True);main(p.parse_args().release)

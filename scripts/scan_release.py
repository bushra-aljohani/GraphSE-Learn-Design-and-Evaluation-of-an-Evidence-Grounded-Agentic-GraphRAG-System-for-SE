"""Scan release content without treating required reference metadata as passages.

Eight consecutive normalized source words in a content field trigger a hit.
Concept labels, section paths, pages, IDs, hashes and four-field references
are metadata, not passage text. No matches or secrets are printed.
"""
from pathlib import Path
import argparse,ast,csv,io,json,re,unicodedata
WORD=re.compile(r"[\w]+(?:[-\u2019'][\w]+)*",re.UNICODE)
METADATA={'section','breadcrumb','name','concept_name','node_name','gold_names','source_names','from','to','from_name','to_name','source_concept','target_concept','title','ka','ka_id','topic','logical_leaf_id','chunk_id','source_chunk_id','source_id','node_id','concept_id','concept_ids','id','sha256','hash','source_book','ref_id','source_record_hash','basis_leaf_ids','normalized_sentence_sha256'}
def words(s):return[m.group().casefold()for m in WORD.finditer(unicodedata.normalize('NFKC',s))]
def strings(value,key=None):
 if key in METADATA:return
 if isinstance(value,dict):
  if set(value)=={'chunk_id','section','page','sha256'}:return
  for k,v in value.items():yield from strings(v,k)
 elif isinstance(value,list):
  for x in value:yield from strings(x,key)
 elif isinstance(value,str):
  try:parsed=json.loads(value)
  except(ValueError,TypeError):parsed=None
  if isinstance(parsed,(dict,list)):yield from strings(parsed)
  else:yield value

def main():
 p=argparse.ArgumentParser();p.add_argument('--release',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--chunks',type=Path,required=True);p.add_argument('--output',type=Path);a=p.parse_args();root=a.release.resolve();grams=set()
 for line in a.chunks.read_text(encoding='utf-8-sig').splitlines():
  if line.strip():
   ts=words(json.loads(line)['text']);grams.update(tuple(ts[i:i+8])for i in range(len(ts)-7))
 source_hits=[];secret_hits=[];personal_hits=[];exclusion_hits=[];files=0;total=0
 secret=re.compile(r'\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{25,}|github_pat_[A-Za-z0-9_]{25,}|AKIA[A-Z0-9]{16})\b|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')
 contact=re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|[A-Za-z]:[\\/]Users[\\/][^\s]+|https?://[^\s\"\'<>]*(?:onrender\.com|supabase\.co|aura\.neo4j\.io)|neo4j\+s://')
 for path in sorted(root.rglob('*')):
  rel=path.relative_to(root)
  if not path.is_file()or any(x in{'.git','_build','__pycache__','node_modules'}for x in rel.parts):continue
  if path==a.output:continue
  files+=1;total+=path.stat().st_size
  if any(part.lower().startswith('.env')or'private'in part.lower()or part.lower().endswith(('.db','.sqlite','.sqlite3','.bundle','.xlsx','.npy','.pdf'))for part in rel.parts):exclusion_hits.append({'path':str(rel),'rule':'excluded artifact type/name'})
  try:text=path.read_text(encoding='utf-8-sig')
  except UnicodeDecodeError:exclusion_hits.append({'path':str(rel),'rule':'unreviewed binary'});continue
  try:
   if path.suffix=='.json':views=strings(json.loads(text))
   elif path.suffix=='.jsonl':views=(s for line in text.splitlines()if line.strip()for s in strings(json.loads(line)))
   elif path.suffix=='.csv':views=(s for row in csv.DictReader(io.StringIO(text))for s in strings(row))
   elif path.suffix=='.py':views=(n.value for n in ast.walk(ast.parse(text))if isinstance(n,ast.Constant)and isinstance(n.value,str))
   else:views=[text]
   for view in views:
    ts=words(view)
    if any(tuple(ts[i:i+8])in grams for i in range(len(ts)-7)):
     source_hits.append({'path':str(rel),'rule':'8 normalized source words in content'});break
  except(ValueError,SyntaxError):exclusion_hits.append({'path':str(rel),'rule':'malformed structured file'})
  for name,pattern,hits in [('secret',secret,secret_hits),('contact/deployment',contact,personal_hits)]:
   for m in pattern.finditer(text):hits.append({'path':str(rel),'line':text.count('\n',0,m.start())+1,'rule':name})
  if path.suffix in{'.json','.jsonl','.csv'}:
   for m in re.finditer(r'"(?:reviewer_id|rater_id|annotator_id)"\s*:\s*"([^\"]+)"',text):
    if not m.group(1).startswith('Rater_'):personal_hits.append({'path':str(rel),'rule':'non-anonymized rating ID'})
 summary={'files_scanned':files,'bytes_scanned':total,'source_text_hits':len(source_hits),'secret_hits':len(secret_hits),'personal_data_hits':len(personal_hits),'exclusion_hits':len(exclusion_hits),'hits':{'source_text':source_hits,'secret':secret_hits,'personal_data':personal_hits,'exclusions':exclusion_hits},'scope':'Public working-tree files excluding .git, _build, caches and this generated report. JSON/CSV content fields and Python string literals scanned independently to avoid matches spanning unrelated fields. Required concept/section/ID/hash/reference metadata is excluded from passage detection. Known credential formats, contact/deployment patterns and explicit rating IDs are checked separately. A scoped reproducible scan, not a universal absence proof.'}
 if a.output:a.output.write_text(json.dumps(summary,indent=2),encoding='utf-8')
 print(json.dumps({k:v for k,v in summary.items()if k!='hits'},indent=2))
 raise SystemExit(bool(source_hits or secret_hits or personal_hits or exclusion_hits))
if __name__=='__main__':main()

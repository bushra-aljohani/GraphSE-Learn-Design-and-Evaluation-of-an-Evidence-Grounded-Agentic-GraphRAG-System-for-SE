"""Restore redacted passages from authorized local inputs into a separate directory.

No download, model call or source-project write is performed. Exact hashes are
mandatory. Rejected/defective spans and differently formatted fragments can
require an exact local mapping; unresolved hashes cause failure, not invention.
"""
from __future__ import annotations
import argparse,ast,csv,hashlib,json,re,shutil
from pathlib import Path
MARKER=re.compile(r'\[PASSAGE:([a-f0-9]{64})\]')
REF_KEYS={'chunk_id','section','page','sha256'}
def digest(s):return hashlib.sha256(s.encode()).hexdigest()
def read_records(p):
    if p.suffix=='.jsonl':return[json.loads(x)for x in p.read_text(encoding='utf-8-sig').splitlines()if x.strip()]
    return json.loads(p.read_text(encoding='utf-8-sig'))
def restore_value(value,mapping):
    if isinstance(value,dict):
        if set(value)==REF_KEYS:return mapping[value['sha256']]
        return{k:restore_value(v,mapping)for k,v in value.items()}
    if isinstance(value,list):return[restore_value(x,mapping)for x in value]
    if isinstance(value,str):return MARKER.sub(lambda m:mapping[m.group(1)],value)
    return value
class RestorePython(ast.NodeTransformer):
    def __init__(self,mapping):self.mapping=mapping
    def visit_Constant(self,node):
        if isinstance(node.value,str):node.value=restore_value(node.value,self.mapping)
        return node

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--release',type=Path,default=Path(__file__).resolve().parents[1]);p.add_argument('--chunks',type=Path);p.add_argument('--passage-map',type=Path);p.add_argument('--output',type=Path);p.add_argument('--check-only',action='store_true');a=p.parse_args()
    root=a.release.resolve();refs=read_records(root/'data/passage_references.json');locators=read_records(root/'data/passage_locators.json');mapping={}
    if a.passage_map:
        records=read_records(a.passage_map)
        if isinstance(records,dict):records=[{'sha256':k,'text':v}for k,v in records.items()]
        for r in records:
            text=r['text'];h=r.get('sha256')or digest(text)
            if digest(text)!=h:raise SystemExit('Local passage-map hash mismatch')
            mapping[h]=text
    chunks={}
    if a.chunks:chunks={r['chunk_id']:r for r in read_records(a.chunks)}
    for ref in refs:
        h=ref['sha256']
        if h in mapping:continue
        locator=locators.get(h,{})
        chunk=chunks.get(locator.get('chunk_id'))
        if chunk and locator.get('method')=='exact':
            text=chunk['text'][locator['start']:locator['end']]
            if digest(text)==h:mapping[h]=text
        elif chunk and locator.get('method')=='normalized_search':
            import unicodedata
            normalized=' '.join(unicodedata.normalize('NFKC',chunk['text']).replace('*','').split())
            length=locator['target_length']
            for start in range(max(0,len(normalized)-length+1)):
                candidate=normalized[start:start+length]
                if digest(candidate)==h:
                    mapping[h]=candidate
                    break
    missing=sorted({r['sha256']for r in refs}-set(mapping))
    summary={'references':len(refs),'resolved':len(refs)-len(missing),'unresolved':len(missing),'missing_hashes':missing,'network_calls':0}
    print(json.dumps(summary,indent=2))
    if missing:raise SystemExit('Unresolved hashes: supply exact authorized local strings with --passage-map; no text was written.')
    if a.check_only:return
    if not a.output:raise SystemExit('--output is required unless --check-only is used')
    dest=a.output.resolve()
    if dest==root or dest.is_relative_to(root)or dest.exists():raise SystemExit('Output must be a NEW directory outside the release')
    dest.mkdir(parents=True)
    for src in root.rglob('*'):
        rel=src.relative_to(root)
        if not src.is_file()or any(x in{'.git','_build','__pycache__'}for x in rel.parts):continue
        target=dest/rel;target.parent.mkdir(parents=True,exist_ok=True)
        if src.suffix in{'.json','.jsonl'}:
            value=read_records(src);value=restore_value(value,mapping)
            text=''.join(json.dumps(x,ensure_ascii=False)+'\n'for x in value)if src.suffix=='.jsonl'else json.dumps(value,indent=2,ensure_ascii=False)+'\n'
            target.write_text(text,encoding='utf-8')
        elif src.suffix=='.py':
            tree=RestorePython(mapping).visit(ast.parse(src.read_text(encoding='utf-8-sig')));ast.fix_missing_locations(tree);target.write_text(ast.unparse(tree)+'\n',encoding='utf-8')
        elif src.suffix=='.csv':
            with src.open(encoding='utf-8-sig',newline='')as f:
                rd=csv.DictReader(f);headers=rd.fieldnames;rows=list(rd)
            with target.open('w',encoding='utf-8',newline='')as f:
                wr=csv.DictWriter(f,fieldnames=headers);wr.writeheader()
                for row in rows:
                    clean={}
                    for k,v in row.items():
                        try:parsed=json.loads(v)
                        except(ValueError,TypeError):parsed=None
                        if isinstance(parsed,dict)and set(parsed)==REF_KEYS:clean[k]=mapping[parsed['sha256']]
                        else:clean[k]=restore_value(v,mapping)
                    wr.writerow(clean)
        else:
            try:target.write_text(restore_value(src.read_text(encoding='utf-8'),mapping),encoding='utf-8')
            except UnicodeDecodeError:shutil.copyfile(src,target)
    (dest/'REBUILT_LOCAL_ONLY.txt').write_text('Contains restored licensed passages. Private local use only. Do not commit or redistribute.\n',encoding='utf-8')
if __name__=='__main__':main()

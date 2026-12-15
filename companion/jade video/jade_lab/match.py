"""Recover original filenames from the two native catalogues and FVideo's cross-reference."""
import re,json,subprocess,concurrent.futures
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent
def match():
    read=lambda name:next(ROOT.glob(name)).read_text()
    paths={p.stem.split('-')[-1]:p for p in ROOT.glob('[老张]*/*.mp4')}
    refs={k:t for k,t in re.findall(r'^## ([ZP]\d+)｜.*?\n- .*?-([a-f\d]{12})\.mp4',read('拾花集24条终*md'),re.M)}
    old=dict(re.findall(r'\*\*(O\d+)\*\* \| `#(\d+)`',read('老目录48条*md')))
    idmap={v:k for k,v in old.items()}
    rows=re.split('^### #',next((ROOT.parent/'fvideo/docs').glob('101条锦*md')).read_text(),flags=re.M)
    expected={}
    for row in rows[1:]:
        n=re.search(r'对应新增 (N\d+)',row)
        k=n[1] if n else idmap.get(row[:3])
        if not k: continue
        m=re.search(r'-([0-9a-f]{12})\.mp4',row)
        if m: refs[k]=m[1]
        else:print('NO REF',row[:320])
        expected[k]=float(re.search(r'（([\d.]+)s',row)[1])
    ids=sorted(p.stem.split('_')[0] for p in (ROOT/'锦蝉母题').glob('*/*.md'))
    result={}
    def check(k):
        if refs.get(k) not in paths:print('NO MATCH',k,refs.get(k));return
        f=paths[refs[k]]
        d=float(subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','csv=p=0',str(f)]))
        if abs(d-expected.get(k,d))>.12: print('CHECK',k,d,expected[k],f)
        result[k]=str(f.relative_to(ROOT))
    with concurrent.futures.ThreadPoolExecutor(6) as pool:list(pool.map(check,ids))
    print('mapped',len(result),len(set(result.values())),len(ids))
    if len(result)==len(set(result.values()))==len(ids)==96:
        (ROOT/'jade_lab/data/mapping.json').write_text(json.dumps(dict(sorted(result.items())),ensure_ascii=False,indent=2))
if __name__=='__main__':match()

"""Catalogue of sources, observations and editable creative work."""
from __future__ import annotations
import collections, json, math, os, re, statistics, tempfile, threading
from pathlib import Path
from functools import lru_cache

HERE = Path(__file__).resolve().parent
ROOT, DATA = HERE.parent, HERE / 'data'
BOOK, MEDIA, NOTES, UPLOADS, DRAFTS = [DATA/n for n in ['mapping.json','media','reviews','imports','drafts']]
for d in (NOTES, UPLOADS, DRAFTS): d.mkdir(exist_ok=True, parents=True)

def read(p):
    return json.loads(p.read_text(encoding='utf-8'))

def save(p, data):
    p.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=p.parent,delete=False) as tmp:
        json.dump(data,tmp,ensure_ascii=False,indent=2,allow_nan=False)
    os.replace(tmp.name,p)

def spoken(s):
    return len(re.sub(r'[^\w\u3400-\u9fff]', '', s))

def catalog():
    out={}
    mapping=read(BOOK)
    for path in sorted((ROOT/'锦蝉母题').glob('*/*.md')):
        txt=path.read_text()
        meta={k:json.loads(v) for k,v in (line.split(': ',1) for line in txt.split('---',2)[1].splitlines() if ': ' in line)}
        k=meta['编号']
        copy, prompt=txt.split('## 口播文案',1)[1].split('## 视频提示词',1)
        item=dict(id=k,title=path.stem.split('_',1)[1],region=meta['地区'],author=meta['来源'],
                  theme=meta['母题'],hook=meta['开场钩子'],cta=meta['留言口令'],target=meta['时长秒'],
                  copy=copy.strip(),prompt=prompt.strip().removeprefix('```text').removesuffix('```').strip(),
                  source='library',source_brand='老苏翡翠' if k in ('N01','N02') else '锦蝉珠宝',path=mapping[k],filename=Path(mapping[k]).name)
        if not item['prompt'] or not item['copy'] or k in out: raise ValueError('稿件缺失或重复 '+k)
        out[k]=item
    if set(out)!=set(mapping):raise ValueError('原片对照表与稿件未一一匹配')
    return {k:out[k] for k in sorted(out,key=lambda k:('PZNO'.index(k[0]),k))}

LIB=catalog()
_REGISTRY_LOCK=threading.RLock()
_NUMBER={k:n for n,k in enumerate(LIB,1)}
_PAIR={'P04':'N04','N04':'P04'}

def variants():
    # The old editorial catalogue grouped these cuts together. Keep each video's
    # measurements and analysis independent, without altering the 96-clip baseline.
    film=next((ROOT/'老彭台湾3').glob('*-05bf7f72aa6c.mp4'),None)
    if not film or not (MEDIA/'N04'/'media.json').is_file():return {}
    return {'N04':dict(id='N04',title='翡翠界蜜雪冰城 · 蜜雪短版',region='台湾',author='老彭',
               theme='展厅探店',hook='品牌类比',cta='打个一问位置',target=None,copy='',prompt='',
               source='version',source_brand='锦蝉珠宝',path=str(film.relative_to(ROOT)),filename=film.name)}

def register(meta):
    """Commit a validated local video exactly once. Its template number survives restarts."""
    k=meta['id']
    if not re.fullmatch('U[a-f0-9]{16}',k):raise ValueError('导入编号不正确')
    with _REGISTRY_LOCK:
        dest=UPLOADS/k/'meta.json'
        if dest.exists():return read(dest)
        numbers=[read(p).get('template_no',0) for p in UPLOADS.glob('U*/meta.json')]
        meta=dict(meta,template_no=max([len(LIB)+len(numbers),*numbers])+1)
        save(dest,meta)
        return meta

def featured(k,flag=None):
    with _REGISTRY_LOCK:
        path=DATA/'featured.json'
        prefs=read(path) if path.is_file() else {}
        if flag is not None:
            base(k)
            if type(flag) is not bool:raise ValueError('爆款标记需要布尔值')
            prefs[k]=flag
            save(path,prefs)
        return prefs.get(k,k in _PAIR)

def base(k):
    if k in LIB:return LIB[k].copy()
    if k=='N04':return variants()[k]
    if re.fullmatch('U[a-f0-9]{16}',k) and (UPLOADS/k/'meta.json').is_file():return read(UPLOADS/k/'meta.json')
    raise KeyError('无此案例')

def ids():
    imported=sorted(UPLOADS.glob('U*/meta.json'),key=lambda p:-p.stat().st_mtime_ns)
    return [p.parent.name for p in imported]+list(LIB)+list(variants())

def source(k):
    b=base(k)
    return (UPLOADS/k if b['source']=='import' else ROOT)/b['path']

def info(k, detailed=True):
    b=base(k)
    b.pop('path')
    template='P04' if k=='N04' else k
    if 'template_no' not in b:
        b['template_no']=_NUMBER.get(template)
        if b['template_no'] is None: # backward-compatible legacy imports
            files=sorted(UPLOADS.glob('U*/meta.json'),key=lambda p:p.stat().st_mtime_ns)
            b['template_no']=len(LIB)+1+[p.parent.name for p in files].index(k)
    b.update(template_id=template,featured=featured(k),
             version_label={'P04':'长版','N04':'短版'}.get(k,''),
             related_id=_PAIR.get(k,'') if k in _PAIR and variants() else '')
    folder=MEDIA/k
    mp=folder/'media.json'
    data=read(mp if mp.is_file() else folder/'visual.json')
    review=NOTES/(k+'.json')
    r=read(review) if review.exists() else {}
    if r and (r.get('sha256')!=data['sha256'] or len(r['descriptions'])!=len(data['shots'])): r={}
    if r and b['source']=='import':
        b.update({f:r[f] for f in ['theme','hook','title','cta','region'] if r.get(f)})
    b.update(duration=data['duration'],cover='/frame/'+k+'/'+data['shots'][0]['image'],
             status='ready' if r else 'measured',shot_count=len(data['shots']))
    if not detailed:
        return {key:val for key,val in b.items() if key not in ('copy','prompt')}
    for i,s in enumerate(data['shots']):
        s['image']='/frame/'+k+'/'+s['image']
        s['description']=r['descriptions'][i] if r else ''
    b.update(data)
    b.update(video='/video/'+k,analysis=r.get('analysis'),draft=r.get('draft'),model=r.get('model',''),
             corrected=r.get('corrected',''),audit=r.get('audit',''),experiment=r.get('experiment',''))
    if b['draft']: b['draft']['key']=unique(b['draft'])
    b['source_prompt']=reconstruction(b)
    b['source_cta']=r.get('cta','')
    b['source_hook']=r.get('hook','')
    b['source_title']=r.get('title','')
    if k in ('N01','N02'): b['warnings'].append('第三位参考主播老苏，原片品牌为老苏翡翠。此片已计入全库统计。')
    if k=='N04':b['warnings'].append('老彭台湾短版。7.65 秒字幕写「蜜雪」，与 P04 的完整「蜜雪冰城」不同。此版独立分析，不计入原 96 条基准。')
    if r.get('warnings'):b['warnings']+=r['warnings']
    return b

RESULTS=DATA/'results'
def unique(d):
    import hashlib
    return hashlib.sha256((d['prompt']+'\n'+d['test']).encode()).hexdigest()[:24]

def experiment(key,payload=None):
    if not re.fullmatch('[a-f0-9]{24}',key):raise ValueError('测试编号无效')
    dest=RESULTS/(key+'.json')
    if payload is None:return read(dest) if dest.is_file() else {}
    if not isinstance(payload,dict) or payload.get('metric') not in ['有效评论','有效询价','到店']:
        raise ValueError('请选择一致的统计口径')
    obj={'metric':payload['metric']}
    parts=[]
    for side in ('a','b'):
        row=payload.get(side)
        if not isinstance(row,list) or len(row)!=3 or any(type(v)!=int or not 0<=v<=10**12 for v in row):
            raise ValueError('请填写非负整数')
        views,held,converts=row
        if views==0 or held>views or converts>views:raise ValueError('播放量需大于零。看满 3 秒数、有效行动人数均不能超过播放量。')
        obj[side]=row
        parts.append(f"{side.upper()} 版 3 秒留存 {held/views:.1%}，每千次播放带来 {converts*1000/views:.2f} 次{obj['metric']}。")
    a,b=obj['a'],obj['b']
    changes=[b[i]*a[0]-a[i]*b[0] for i in (1,2)]
    if min(changes)>0:direction='B 版两项都高。'
    elif max(changes)<0:direction='A 版两项都高。'
    elif changes==[0,0]:direction='两项持平。'
    else:direction='未出现两项都高的版本，建议拆分变量复测。'
    obj['summary']='\n'.join(parts+[direction+'仅描述本次样本，需保持时段、预算与受众一致，复测后再决定。'])
    save(dest,obj)
    return obj


def reconstruction(d):
    w,h=d['width'],d['height']
    orient='竖屏' if h>w else '横屏' if w>h else '方形'
    timeline=[f"{orient} {w}×{h}，总长 {d['duration']:.2f} 秒。保持同一主体和实物细节，按下列时间点剪接。用自有品牌和出镜素材，去除原片商标、水印与促销字幕。"]
    if d['analysis']:timeline.append('叙事顺序　'+d['analysis']['structure'])
    for i,s in enumerate(d['shots'],1):
        frame=s['description'] or f"参考第 {i} 镜 {s['frame']:.2f} 秒关键帧的主体位置与构图"
        timeline.append(f"{s['start']:.3f}–{s['end']:.3f} 秒　{frame}")
    timeline.append('仅借用画面顺序和节奏。原声识别文字与时间轴见原片分镜，品牌、售价和服务须按当期事实改写。')
    return '\n'.join(timeline)

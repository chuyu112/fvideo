"""Refresh local Markdown reading copies from cached results. No network writes."""
from pathlib import Path
from urllib.parse import quote
from lab import LIB,DATA,HERE,info,read,spoken
from reports import case_md,digest,export_all,summary
from reason import recent

OUT=HERE/'成果'
def render():
    rows=[info(k) for k in LIB]
    assert len(rows)==96 and all(d['draft'] and d['analysis'] for d in rows)
    series=OUT/'逐条拆解'
    series.mkdir(parents=True,exist_ok=True)
    index=['# 96 条原片与拾花集升级稿','每条都有原片口播、镜头证据、原有改写和提示词、具体改拍方案及测试方法。点击编号阅读，点击原片播放核对。\n','| 编号 | 主题 | 原片品牌与主播 | 地区 | 实测时长 | 分镜数 | 旧稿字/秒 | 新稿字/秒 | 原片 |','|---|---|---|---|---:|---:|---:|---:|---|']
    clean=['# 拾花集珠宝 · 花花的 96 条拍摄方案','每稿含口播正文、按发声字数估算的镜头时长和一个单变量测试。实拍前请对照实物排练，商品、光线和场景以现场为准。']
    for d in rows:
        k=d['id'];r=d['draft'];name=k+'.md'
        video=quote(LIB[k]['path'],safe='/')
        intro=f'[返回索引](../逐条索引.md) · [打开原片](../../../{video})\n\n'
        film='\n\n'.join('**'+str(i+1)+'**　'+str(s['frame'])+' 秒\n\n![实测画面](../../data/media/'+k+'/'+Path(s['image']).name+')' for i,s in enumerate(d['shots']))
        (series/name).write_text(intro+case_md(d)+'\n### 原片关键帧\n\n'+film+'\n')
        index.append(f"| [{k}](逐条拆解/{name}) | {d['title']} | {d['source_brand']} · {d['author']} | {d['region']} | {d['duration']:.2f} | {len(d['shots'])} | {spoken(d['copy'])/(d['target']-1):.1f} | {spoken(r['copy'])/(r['seconds']-1):.1f} | [核对](../../{video}) |")
        clean+=[f"## {k} · {r['title']}",r['reference'],r['copy'],r['prompt'],r['test']]
    (OUT/'逐条索引.md').write_text('\n'.join(index)+'\n')
    (OUT/'综合评价.md').write_text(digest(rows)+'\n[查阅全部案例](逐条索引.md)\n')
    (OUT/'96条完整拆解.md').write_text(export_all(rows))
    (OUT/'花花96条升级稿与分镜提示词.md').write_text('\n\n'.join(clean)+'\n')
    sample_docs=['# 花花试拍稿 · 到店与询价','以下为创作台实测生成的两份新稿。试拍前请核对实物是否符合镜头前提。']
    for file in ['20261214_210014_172115.json','20261214_210935_833312.json']:
        if not (DATA/'drafts'/file).exists():continue
        r=read(DATA/'drafts'/file)
        sample_docs.extend(['## '+r['region']+' · '+str(r['seconds'])+' 秒 · '+r['title'],r['reference'],'### 口播',r['copy'],'### 分镜提示词',r['prompt'].replace('@圖片','@图片').replace('@音頻','@音频'),'### 怎么比较两版',r['test']])
    if len(sample_docs)>2:(OUT/'创作台试拍样稿.md').write_text('\n\n'.join(sample_docs)+'\n')
    print(len(rows),'reviews,',sum(len(d['shots']) for d in rows),'shots,',len(set(d['draft']['copy'] for d in rows)),'different scripts')
if __name__=='__main__':render()

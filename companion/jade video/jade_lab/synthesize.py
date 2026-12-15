# coding: utf-8
"""Synthesize patterns after per-video GPT analysis without calling any generation platform."""
from lab import LIB, DATA, NOTES, info, read, save
from reason import invoke, obj, array, strings, RULES, MODEL
from reports import summary
import json, time
from polish import polish

def produce():
    for k in LIB:polish(k)
    rows=[info(k) for k in LIB]
    assert all(d['analysis'] for d in rows)
    facts=summary(rows)
    compact=[dict(id=d['id'],主播=d['author'],地区=d['region'],秒=d['duration'],镜=len(d['shots']),
                  原片首句=d['corrected'][:37],原片收口=d['corrected'][-26:],内容=d['analysis']['structure'],
                  问题=d['analysis']['weakness'],新版=d['draft']['copy']) for d in rows]
    prompt=RULES+"""
基于全部 96 条逐片结果，给拾花集珠宝、主播花花的内容负责人一份精炼的跨片评审，比较原片与改进稿。原案 94 条锦蝉珠宝（老彭、张圆圆），2 条老苏翡翠（老苏）。以保住有效停留、评论询价或到店为目标。已有汇总页提供秒数、题材分布、词速、三秒切镜和 CTA 频次，不要重复这些数字。insights 数组返回恰好五条，分别比较三位主播的分工与可迁移的招式、跨地区调整、哪类内容实际支撑了口头主张、哪些转化动作更可能留下购买意图、改进稿相对原片还有什么短板。每条标题短而有判断，正文 100–160 字，至少举两个有实际细节的正确编号，不能把新稿描述当原片。避免复制旧稿承诺。actions 返回三条不同而可直接试拍的创意，分别讲到店、询价和送礼。每条不超过120字，含参考编号、一句真实可念的开场、第二个镜头和一条引导。不可编造后台效果。中文简体。\n"""+json.dumps(compact,ensure_ascii=False)
    result=invoke(prompt,obj(insights=array(obj(**strings('title','text'))),actions=array({'type':'string'})),timeout=360)
    assert len(result['insights'])>=4
    save(DATA/'synthesis.json',dict(result,model=MODEL,count=len(rows)))
    print('已汇总',len(rows),flush=True)

if __name__=='__main__':
    for _ in range(150):
        if all((NOTES/(k+'.json')).exists() for k in LIB):
            produce()
            break
        time.sleep(2)
    else:raise RuntimeError('个别视频尚未完成分析')

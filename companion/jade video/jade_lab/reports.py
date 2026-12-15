"""Statistics use measured timelines. Qualitative judgement and ad outcomes stay separate."""
from collections import Counter
from statistics import median
from lab import LIB, DATA, info, read, ids, spoken

def rates(d):
    return spoken(d['copy'])/max(1,d['target']-1)

def summary(rows=None):
    if rows is None:rows=[info(k) for k in ids()]
    core=[d for d in rows if d['source']=='library']
    added=[d for d in rows if d['source']=='import']
    done=[d for d in rows if d['analysis']]
    def dist(field):
        return [dict(name=name,count=count) for name,count in Counter(d[field] for d in rows).most_common()]
    def med(seq):return round(median(seq)+1e-7,1)
    n=len(rows)
    quick=sum(any(0<s['start']<3 for s in d['shots']) for d in rows)
    shots=sum(len(d['shots']) for d in rows)
    length=sum(d['duration'] for d in rows)
    counts=Counter(d['cta'] for d in core)
    high=sum(rates(d)>5 for d in core)
    ready=[d for d in core if d['draft']]
    density=med([rates(d['draft']|{'target':d['draft']['seconds']}) for d in ready]) if ready else 0
    findings=[
        dict(title='先看前三秒出现了什么',text=f'{n} 条原片中有 {quick} 条在前三秒检测到画面切换，含封面闪切。单个候选镜头的时长中位数为 {med([s["end"]-s["start"] for d in rows for s in d["shots"]])} 秒。首镜可试 Z05 的揭布露镯，再借 N38 改进稿的拍法，在同一手腕上对照两种色调，让观众尽早看到选择依据。'),
        dict(title='口播能否按时说完',text=f'原有 {len(core)} 条拾花集稿中，{high} 条按预留 1 秒收尾估算需超过每秒 5 个发声字，整库旧稿中位数 {med([rates(d) for d in core])} 字/秒。'+(f'已完成的 {len(ready)} 条新稿中位数为 {density} 字/秒。' if ready else '')+'这是排练提示，数字读法和停顿会改变实际用时。'),
        dict(title='一个留言词能说明多少需求',text=f'旧稿中 {counts["翡翠"]} 条用“翡翠”，{counts["加一"]} 条用“加一”。以 N23 为例，想知道手镯尺寸的观众可以直接说自己常戴的圈口。把有需求的评论与只跟口令的评论分开统计。'),
    ]
    by=[]
    for name in ['老彭','张圆圆','老苏']:
        group=[d for d in core if d['author']==name]
        if group:
            by.append(f'{name} {len(group)} 条，时长中位数 {med([d["duration"] for d in group])} 秒，镜头数中位数 {med([len(d["shots"]) for d in group]):g} 个')
    findings.append(dict(title='三位参考主播的节奏',text='。'.join(by)+'。锦蝉珠宝的老彭、张圆圆共 94 条。老苏翡翠的 N01、N02 适合作为迎客和工艺展示的参考，样本少，不能据此排主播名次。'))
    actions=['第一轮只换开头。用同一中段与结尾，对比先出镜提问和先展示两只实物。看 3 秒留存、8 秒留存和完播。','第二轮只换评论引导。原口令对比一个款式选择题。按相同投放窗口、地区、受众、预算统计每千次播放的有效询价与可归因到店。','保留能同时留人和带来有效咨询的版本。小样本或两项结果相反时继续验证，避免把播放热度等同于销售。']
    master=DATA/'synthesis.json'
    if master.is_file():
        extras=read(master)
        findings+=extras['insights']
        actions=extras['actions']+actions
    if any(d['id']=='N04' for d in rows):
        findings.insert(0,dict(title='同一模板的两版实拍',text='P04 和 N04 都是老彭在台湾介绍锦蝉珠宝。长版完整说出「蜜雪冰城」，短版只说「蜜雪」。短版提前约 4 秒邀请观众问位置，长版末词后多留约 0.59 秒。两版分别计入视频统计，原始 96 条基准不变。'))
    if added:
        findings.insert(0,dict(title='新片与原库的距离',text=f'新导入 {len(added)} 条，时长中位数 {med([d["duration"] for d in added])} 秒。基准库 {len(core)} 条中位数为 {med([d["duration"] for d in core])} 秒。'+ ' '.join(f'{d["title"]} · '+(d['analysis']['verdict'] if d['analysis'] else '已完成本地测量，尚未深拆。') for d in added[:3])))
    return dict(count=n,templates=len({d.get('template_id',d['id']) for d in rows}),baseline=len(core),
                featured=sum(bool(d.get('featured')) for d in rows),median=med([d['duration'] for d in rows]),shots=shots,seconds=round(length,2),ready=len(done),
                regions=dist('region'),authors=dist('author'),themes=dist('theme'),insights=findings,actions=actions)

LABELS={'audience':'观众处境','hook':'首三秒','structure':'原片叙事与镜头','strength':'值得保留','weakness':'潜在流失点','upgrade':'具体改拍','verdict':'可迁移的做法'}
def case_md(d):
    k=d['id']
    out=[f"## {k} · {d['title']}",f"{d.get('source_brand','')} · {d['author']} · {d['region']} · 实测 {d['duration']:.3f} 秒 · {len(d['shots'])} 个候选镜头",f"原文件　{d['filename']}",
         f"分析　{d['model'] or '本地测量'}　｜　转写　{d['transcript_source']}",*d['warnings']]
    if d['analysis']:
        out.append('原片行动引导　'+d['source_cta'])
        out+=['### GPT 复盘']+[f"**{v}**　{d['analysis'][key]}" for key,v in LABELS.items()]
    if d['corrected']:out+=['### 原片口播参考校订稿',d['corrected']]
    out+=['### 原片机器转写',d['transcript'] or '无可用语音','### 实测分镜','镜头边界为逐帧画面差异估计，台词按语音时间戳分配，金额与专名请回看原片。']
    for i,s in enumerate(d['shots'],1):
        out.append(f"{i}. **{s['start']:.3f}–{s['end']:.3f} 秒**　{s['description']}　{('原声机转「'+s['speech']+'」') if s['speech'] else ''}")
    out+=['### 原片镜头提示词推演', '由原片节奏与可见画面反推，无法还原原作者实际输入的提示词。',d['source_prompt']]
    if d['copy']:out+=['### 拾花集既有改写 · '+str(d['target'])+' 秒',d['copy'],d['audit'],'### 既有提示词',d['prompt']]
    if d['draft']:
        r=d['draft']
        out+=['### 拾花集珠宝 · 花花改进稿',r['title'],r['reference'],r['copy'],'### 新版分镜与完整提示词',r['prompt'],'### 单变量测试',r['test']]
    return '\n\n'.join(out)+'\n'
def digest(rows=None):
    s=summary(rows)
    parts=['# 拾花集珠宝 · 视频拆解综合评价',f"原片 {s['count']} 条，共 {s['seconds']} 秒，时长中位数 {s['median']} 秒，测得 {s['shots']} 个候选镜头。已完成 {s['ready']} 条 GPT 分析。",
           '统计口径为匹配的原片、旧稿和新稿。未提供投放后台数据，留人与转化判断均需实验验证。']
    for key,label in [('authors','参考主播'),('regions','地区'),('themes','母题')]:
        parts+=['## '+label,' · '.join(x['name']+' '+str(x['count'])+' 条' for x in s[key])]
    for i in s['insights']:parts+=['## '+i['title'],i['text']]
    parts+=['## 建议试拍']+['- '+a for a in s['actions']]
    return '\n\n'.join(parts)+'\n'
def export_all(rows=None):
    if rows is None:rows=[info(k) for k in ids()]
    return digest(rows)+'\n# 单片拉片与改进方案\n\n'+'\n---\n\n'.join(case_md(d) for d in rows)

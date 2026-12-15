"""Grounded second pass for live clips. The two Mixue edits have separate source hashes."""

from __future__ import annotations
import json, tempfile
from pathlib import Path
import lab, reason
from reason import obj, strings, array
from lab import read, save

SCHEMA = obj(
    beats=array(
        obj(start={"type": "number"}, end={"type": "number"}, **strings("evidence", "intent", "risk", "edit"))
    ),
    conversion=obj(**strings("promise", "proof", "friction", "action")),
    transfer=obj(**strings("keep", "change", "avoid")),
    test=obj(**strings("hypothesis", "control", "variant", "measure")),
)
VERIFIED = {
    "N04": "老彭台湾短版，开屏直销展和500块能买几件翡翠。7.23秒画面已有「蜜雪」，7.65秒中文字幕只写「蜜雪」，7.90秒切走。本片机转「秘血」校为「蜜雪」，不要补写冰城。16.87秒是菜摊背景与手镯袋，24.10秒红字500都不用。品牌锦蝉珠宝。",
    "P04": "老彭台湾长版，首帧直销展和500块能买几件翡翠。8.33秒在展厅铺垫，9.15至9.90秒画面写完整「蜜雪冰城」。13.89秒托盘铺货，27.78秒金色数字，30.56秒举一根手指。品牌锦蝉珠宝。",
}


def add_evidence(k, case, images, temp, evidence):
    frames = evidence.get("frames") or []
    if k in VERIFIED:
        case["人工核对"] = VERIFIED[k]
    if frames:
        sheet, order = reason.contact(
            k, frames, temp, source=lab.DATA / "live" / k / "frames", label="-timeline"
        )
        images.append(sheet)
        case["额外时序图对应秒数"] = [frames[i]["time"] for i in order]
        case["原片屏幕文字机器识别仅作参考"] = [[f["time"], f["text"][:180]] for f in frames if f.get("text")]
    if "windows" in evidence:
        case["逐词对齐后的分段"] = evidence["windows"]


def diagnosis_path(k):
    return lab.DATA / "live" / k / "diagnosis.json"


def cached(k, d):
    path = diagnosis_path(k)
    if not path.exists():
        return None
    item = read(path)
    if item.get("sha256") == d.get("sha256") and item.get("schema") == 1:
        return item["diagnosis"]


def validate(item, duration):
    def check(val, fmt):
        if fmt["type"] == "object":
            for name, sub in fmt["properties"].items():
                check(val[name], sub)
        if fmt["type"] == "array":
            for part in val:
                check(part, fmt["items"])
        if fmt["type"] == "string" and (not isinstance(val, str) or not val.strip()):
            raise ValueError("GPT 返回了空的诊断项")

    check(item, SCHEMA)
    beats = item["beats"]
    if not (min(4, max(1, int(duration / 3))) <= len(beats) <= 12):
        raise ValueError("分析段落数量异常")
    last = 0
    for row in beats:
        a, b = row["start"], row["end"]
        if not (abs(a - last) <= 0.12 and 0 <= a < b <= duration + 0.12):
            raise ValueError("分段时码未与视频对齐")
        row["start"] = last
        last = row["end"] = min(b, duration)
    if abs(last - duration) > 0.12:
        raise ValueError("未分析到片尾")
    beats[-1]["end"] = duration
    return item


def diagnose(k, evidence, progress=lambda *args: None):
    d = lab.info(k)
    known = cached(k, d)
    if known:
        return known
    shots = read(lab.MEDIA / k / "media.json")["shots"]
    with tempfile.TemporaryDirectory(prefix="jade-diagnosis-") as temp:
        sheet, indices = reason.contact(k, shots, Path(temp))
        images = [sheet]
        case = dict(
            编号=k,
            片长秒=d["duration"],
            音轨=d["transcript_source"],
            原声机转=d["transcript"],
            参考校订=d["corrected"],
            第一张图每格的时刻及原片内容=[[shots[i]["frame"], d["shots"][i]["description"]] for i in indices],
            真实时间边界和机转片段=[
                [s["start"], s["end"], s["speech"][:80], s["description"][:40]] for s in d["shots"]
            ],
            基准对照=evidence.get("metrics", []),
            相近案例=evidence.get("matches", []),
        )
        add_evidence(k, case, images, Path(temp), evidence)
        task = (
            reason.RULES
            + """
请独立逐段诊断这条原片。目标是让拍摄团队明白一条片如何被看下去、能否引起有购买意图的留言、询价或到店。只分析这一个版本。附图第一张对应分镜，第二张（如有）是按时间补拍的帧，包括可能只出现一瞬的第0帧，图格从左往右逐行。以画面、对齐过的逐词台词和人工核对为准。快闪、遮挡、推拉或字幕变化也会产生候选切点，不能当成真实叙事镜头。分清画面字卡和实际口播。没有有效音频不得凭字幕补台词。宣传主张没有证据时明确指出，勿当成已证实事实。不要输出任何估算或编造的转化率、掉点数据、完播概率或成绩。
beats 依据真实视频时码写4至8个意义段（不足10秒可1至4段，超过60秒宜8至12段），start/end 是秒数，首段从0开始，末段结束时间严格等于片长，中间首尾相接、不跳秒、不重叠。首3秒单列，单独拆出关键反转、证据出现和收口片段。每段 evidence 具体写看见的对象动作、确有的口播短引文或字卡；intent 观众此刻的心理问题及留人原理；risk 明确一个可能流失或失去信任的原因；edit 写清替换的镜头、动作或一句可拍的花花台词。每项一句中文，针对该镜头，杜绝重复套话。
conversion 从原片 promise 具体承诺、proof 画面能证明多少、friction 从看到行动的阻力、action 只保留一个符合原片目的且能判断意向的动作，给出可说的收口。transfer 迁移给拾花集珠宝花花时 keep 保留的结构、change 换的事物及怎么拍、avoid 不能沿用的内容。test 设计单变量对照试拍。hypothesis 是可证伪假设，control 与 variant 分别是可逐字念或照拍的 A 与 B，除了一个变量其余相同，measure 写明3秒留存和每千次有效行动的统计口径及取舍。全程避免搬用原片受众、角色、品牌、价格或夸张事实到新稿。输出简明具体的中文。
"""
            + json.dumps(case, ensure_ascii=False)
        )
        for attempt in range(2):
            progress(
                90 if not attempt else 96,
                "GPT 正在逐段核对留人理由、画面证据和询价阻力" if not attempt else "正在重新校对每个时段和结尾",
            )
            try:
                result = validate(reason.invoke(task, SCHEMA, images), d["duration"])
                break
            except (KeyError, ValueError, TypeError) as exc:
                if attempt:
                    raise ValueError("逐段复核没有通过校验，请重试。") from exc
                task += "\n上次错误为" + str(exc)[:80] + "，请严格核对起止。"
    save(diagnosis_path(k), dict(schema=1, sha256=d["sha256"], model=reason.MODEL, diagnosis=result))
    return result


def finish_shots(k, progress):
    """Review every uncaptioned shot of a live upload. Commit each batch so a retry resumes it."""
    path = lab.NOTES / (k + ".json")
    record = read(path)
    missing = [i for i, text in enumerate(record["descriptions"]) if text.startswith("未纳入 GPT 抽样")]
    if not missing:
        return
    measured = read(lab.MEDIA / k / "media.json")
    shots = measured["shots"]
    if record["sha256"] != measured["sha256"] or len(shots) != len(record["descriptions"]):
        raise ValueError("分镜和原片不一致，请重新拆解。")
    total = len(shots)
    for offset in range(0, len(missing), 30):
        indices = missing[offset : offset + 30]
        batch = [shots[i] for i in indices]
        count = total - len(missing) + offset
        progress(count, total)
        with tempfile.TemporaryDirectory(prefix="jade-frames-") as temp:
            sheet, _ = reason.contact(k, batch, Path(temp))
            prompt = (
                reason.RULES
                + """
请给这张分镜拼图逐格写可见内容，每格12至35字。逐行从左到右，跳过末行空格。这里是补充取样，各格在时间上未必相连。不要推断画面前后的动作、人物身份或产品真伪。即使重复构图也逐格保留。返回 rows，以输入的整数编号标记对应格。编号和秒数按图格顺序如下。
"""
                + json.dumps([[i + 1, shots[i]["frame"]] for i in indices])
            )
            schema = obj(rows=array(obj(index={"type": "integer"}, description={"type": "string"})))
            result = reason.invoke(prompt, schema, [sheet])["rows"]
            by_index = {row["index"]: row["description"].strip() for row in result}
            if len(result) != len(indices) or not all(by_index.get(i + 1) for i in indices):
                raise ValueError("补充分镜未能逐一对齐。前面的结果已保存，可以继续深拆。")
        for i in indices:
            record["descriptions"][i] = by_index[i + 1]
        record["frames"] = count + len(indices)
        record["warnings"] = [
            v
            for v in record.get("warnings", [])
            if not v.startswith("全片测得 ") and not v.startswith("逐镜复核完成 ")
        ]
        if record["frames"] < total:
            record["warnings"].append(f"逐镜复核完成 {record['frames']}/{total}，其余镜头可继续核对。")
        save(path, record)
        progress(record["frames"], total)

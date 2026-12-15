"""Measured and manually frame-checked landmarks in the two Taiwanese edits."""

from __future__ import annotations
import lab, hashlib

CUTS = ("P04", "N04")
CUES = [
    (
        "第一帧留下两个问题",
        0,
        "先闪过「500块能买几件翡翠」，街头口播把悬念转到地点。",
        0,
        "同一个预算问题，约 0.27 秒进入街头，前三秒已说到地点。",
        "开头同时埋下「能挑几件」和「在哪里」。花花版可一开场就把对照物放到手边，照顾没看清首帧的人。",
    ),
    (
        "从街头走到门口",
        5.56,
        "老彭站在门头前，队伍和招牌同时入画，字幕点出购物新地标。",
        4.82,
        "手势直接引向门口，「新地标」大字加快揭示。",
        "一边说地点，一边给出建筑和动线。仿创用拾花集实际门头和展厅作为线索。",
    ),
    (
        "类比的落点",
        9.15,
        "画面写完整的「蜜雪冰城」，约 10 秒切到立牌。",
        7.65,
        "字幕只写「蜜雪」，约 7.90 秒已切向立牌。",
        "同一个熟悉的消费场景，长版解释得完整，短版更依赖观众听懂简称。迁移时用好挑、预算清楚的实物证据承接，避免把别家品牌当背书。",
    ),
    (
        "揭晓之后给什么证据",
        13.89,
        "整盘吊坠、手镯与展柜，随后老彭回到柜前。",
        12.05,
        "广角扫展厅，再转到托盘和手镯近景。",
        "满柜能说明选择多，无法证明具体库存或低价。给花花一项可用同机位核对的差别，例如同圈口两种条宽。",
    ),
    (
        "怎样表现价格反差",
        19.44,
        "口播提到买菜，画面停在成排手镯上。",
        16.80,
        "口播说到买菜，画面切到有菜摊背景的手镯和布袋。",
        "短版用画面直接接住比喻，长版保留看货时间。可以只换这一镜试拍，用生活化动作比较佩戴效果。",
    ),
    (
        "回答预算悬念",
        27.78,
        "金色「500都不用」留在画面上，接到问位置的口播。",
        24.10,
        "红色「500都不用」快速强调结果，随即收口。",
        "两版都把具体结果留到后段。原片的价格和件数是宣传说法，花花版以镜头中可数、可对照的结果兑现开场。",
    ),
    (
        "让人知道怎么回应",
        30.56,
        "老彭竖起食指，画面独立强调「打个1」。",
        25.70,
        "老彭竖起食指，保留「想知道位置的打個一」整句字幕。",
        "长版给手势更多停留，短版把动作压在片尾。想引导到店，可只让想试戴的观众留言「位置」，便于识别意向。",
    ),
]


def pair():
    from benchmarks import evaluate

    data = [lab.info(k) for k in CUTS]
    stats = [evaluate(d["id"], d, [])["metrics"] for d in data]
    measures = [
        ("原片时长", *(f"{d['duration']:.3f} 秒" for d in data)),
        ("候选镜头", *(f"{len(d['shots'])} 段" for d in data)),
    ]
    for title in ("前3秒口播", "全片口播密度", "每10秒候选切点", "末词后余量"):

        def val(rows):
            result = next((m for m in rows if m["name"] == title), None)
            if result is None or result["value"] is None:
                return "—"
            return f"{result['value']:g} {result['unit']}"

        measures.append((title, *(val(r) for r in stats)))
    measures.append(("问位置口播开始", "约 27.78 秒", "约 23.76 秒"))
    metric_key = hashlib.sha256(("cuts/" + ",".join(d["sha256"] for d in data)).encode()).hexdigest()[:24]
    examples = []
    for key in CUTS:
        path = lab.DATA / "live" / key / "studio_example.json"
        if path.is_file():
            plan = lab.read(path)
            examples.append(
                {
                    field: plan[field]
                    for field in ("skeleton_short_tag", "duration", "copywriting", "video_prompt", "title")
                }
            )
    return dict(
        metric_key=metric_key,
        examples=examples,
        overview="两版都先问预算、再藏地点、最后请观众打一个「一」。短版少 4.93 秒，问位置的口播提前约 4.02 秒。长版把类比说全，片尾多留约 0.59 秒。",
        measures=measures,
        cues=CUES,
        test="先用同一条花花口播、同一地区、相同时长和同一收口，只换首镜。A 版先拍花花拿托盘，B 版先拍两只镯子在同一光线下的条宽差。比较看满 3 秒人数占播放人数的比例，以及每千次播放带来的有效询价人数。两项方向相反时继续复测。",
        note="两个版本均由你标记为爆款。时间取原视频轨，口播字数和末词时间按机器转写统计。镜头边界可能包含快闪和转场。没有投放数据，无法据此断定哪版转化更好。",
    )


def markdown():
    p = pair()
    parts = [
        "# 翡翠界的蜜雪冰城 · 长短两版对照",
        "锦蝉珠宝 · 老彭 · 台湾",
        p["overview"],
        p["note"],
        "| 观察项 | P04 长版 | N04 短版 |\n|---|---|---|\n"
        + "\n".join(f"| {m} | {a} | {b} |" for m, a, b in p["measures"]),
    ]
    for name, ta, va, tb, vb, lesson in p["cues"]:
        parts += ["## " + name, f"**P04　{ta:.2f} 秒**　{va}", f"**N04　{tb:.2f} 秒**　{vb}", lesson]
    parts += ["## 建议先测什么", p["test"]]
    return "\n\n".join(parts) + "\n"

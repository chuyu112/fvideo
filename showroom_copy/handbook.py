"""Render both human-readable guides and a controlled comparison from the live banks."""

from .catalog import COPY, ROOT, VISUAL
from .visuals import video_prompt
from .wording import STORYBOARD_GUIDELINES


def save(name, blocks):
    (ROOT / name).write_text("\n\n".join(blocks) + "\n")


def render():
    blocks = [
        "# 拾花集珠宝 · 展厅口播骨架",
        f"从营销案例中归纳出 {len(COPY)} 种讲法。每条先定主理人或访客，再选一条思路。两种开场示例只给语气，地区、款式和当期信息随任务替换。",
        "同一段故事换市场、数字、货品或留言口令，仍按同一种讲法处理。按主要转折区分骨架。比如“早知道就好了”说的是发现得晚，“差一点就下手”讲的是哪次比较改变了决定。",
        "主理人可邀请观众留下偏好，访客可分享自己的选择或邀请观众讨论。款式多时让它们参与同一个选择。价格、开业、货量、证书、配送和顾客证言只使用当期可核实资料。",
        "[查看独立的拍法](视频提示词骨架.md)　·　[同一篇口播的三种拍法](同一篇口播三种拍法.md)",
    ]
    for family in dict.fromkeys(v["family"] for v in COPY.values()):
        blocks += ["## " + family]
        for row in COPY.values():
            if row["family"] != family:
                continue
            sample = row["examples"]["zh"]
            blocks += [
                f"### {row['id']}　{row['name']}" + ("　·　多款" if row["multi"] else ""),
                row["flow"],
                "\n".join(
                    [
                        "- **主理人开场**　" + sample["host"].replace("{地}", "新加坡"),
                        "- **访客开场**　" + sample["visitor"].replace("{地}", "新加坡"),
                        "- **接到实物**　"
                        + sample["body"].replace("{款}", "手镯、吊坠和戒指" if row["multi"] else "手镯"),
                        "- **收尾示例**　" + sample["end"],
                    ]
                ),
            ]
    save("展厅文案骨架.md", blocks)
    blocks = [
        "# 拾花集珠宝 · 展厅视频提示词骨架",
        f"这 {len(VISUAL)} 种拍法来自配套视频提示词。先读口播定稿，找到观众最需要亲眼看清的东西，再选镜头顺序。文案和拍法独立编号。",
        "## 每条共用",
        STORYBOARD_GUIDELINES,
        "花花全片保持同一身份。主理人接待、介绍、帮挑。访客在柜台外侧逛展、比较、试戴。其他人保持静默。花花迎镜时口型同步，切到货品时用同一把声音接续，每句只说一次。",
        "以当前地区使用中的门头、展厅和本次货品图为准，实际绑定时分配素材编号。参考图未出现的楼层、窗户、城市地标和服务设施不作默认设置。单品前后保持同一件，避免首饰位置、颜色和大小跳变。",
        "同一场景内的动作可以合并或拆镜。按定稿安排说话时间，末尾暂留一秒无台词。短片优先保留最能说明选择理由的画面。镜头不新增台词、活动或承诺。",
        "[查看文案骨架](展厅文案骨架.md)　·　[同一篇口播的三种拍法](同一篇口播三种拍法.md)",
    ]
    for row in VISUAL.values():
        blocks += [
            f"## {row['id']}　{row['name']}" + ("　·　多款" if row["multi"] else ""),
            "适合讲" + "、".join(row["keywords"][:4]) + "等内容。",
            "\n".join(f"{i}. {shot}" for i, shot in enumerate(row["shots"], 1)),
            "**拍摄提醒**　" + row["guard"],
        ]
    save("视频提示词骨架.md", blocks)
    copy = (
        "我在台灣挑手鐲本來只愛濃綠，沒想到配上自己的戒指以後竟然換了淺色。"
        "來拾花集珠寶，我還帶了平常戴的吊墜。"
        "兩只手鐲，單看我喜歡濃色，配在一起，反倒是清淡的這只更襯我。"
        "換成你，會選哪一只？"
    )
    blocks = [
        "# 一篇台湾访客口播，三种拍法",
        "同一位花花、同一组手镯、吊坠和戒指、同一篇 23 秒定稿。只换拍法。演示假设有两只深浅不同的手镯可供对照，实际制片需匹配相应货品图。",
        "> " + copy,
        (
            "| 拍法 | 第一眼看到什么 | 观众怎么理解她改了主意 |\n|---|---|---|\n"
            "| 跟着花花逛 | 人停在柜前 | 先跟她发现另一只手镯 |\n"
            "| 并排比较 | 两只手镯同框 | 直接看两种颜色区别 |\n"
            "| 第一视角试戴 | 从挑选者的位置看货 | 看戴上后与已有首饰是否协调 |"
        ),
    ]
    for idx, code in enumerate(("V03", "V06", "V14"), 1):
        result = video_prompt(
            copy,
            region="台湾",
            role="visitor",
            products=["手鐲", "吊墜", "戒指"],
            seconds=23,
            visual_id=code,
        )
        blocks += [f"## 拍法 {idx}　{VISUAL[code]['name']}", result.replace("\n花花「", "\n\n花花「")]
    save("同一篇口播三种拍法.md", blocks)


if __name__ == "__main__":
    render()

"""Local review packet for P04 and N04, built from the actual clips and Studio plan-only drafts."""

from pathlib import Path
from urllib.parse import quote
import re, subprocess
import comparison, lab, live, media

OUT = lab.HERE / "成果" / "蜜雪冰城双版本"


def render():
    frames = OUT / "核对画面"
    frames.mkdir(exist_ok=True, parents=True)
    packet = comparison.markdown()
    studio = [
        "# 拾花集珠宝 · 花花的两条制作台样稿",
        "这两条都在独立的 FVideo 测试队列完成文案与分镜校验。目标地区为台湾，使用花花主理人视角。只生成文字方案。商品、展厅和试戴效果为拍摄设想，执行前请用实际素材核对。",
        "P04 长版借鉴完整类比和位置引导。N04 短版借鉴简短类比和迅速揭晓。两条任务目标不同，不能直接用来做单变量 A/B 测试。",
    ]
    navigation = []
    for k in comparison.CUTS:
        d = lab.info(k)
        name = k + d["version_label"] + "精细拆解.md"
        link = "../../../" + quote(str(lab.source(k).relative_to(lab.ROOT)), safe="/")
        navigation.append(f"[{k}{d['version_label']}拆解]({name}) · [原片]({link})")
        record = live.export(k)
        record += "\n\n## 镜头核对图\n\n"
        for i, shot in enumerate(d["shots"], 1):
            image = Path(shot["image"]).name
            record += f"**{i:02}　{shot['frame']:.3f} 秒**　{shot['description']}\n\n![分镜 {i}](../../data/media/{k}/{image})\n\n"
        (OUT / name).write_text(
            f"[两版对照](长短版对照.md) · [核对原片]({link}) · [制作台试稿](花花两条制作台样稿.md)\n\n" + record
        )
        path = lab.DATA / "live" / k / "studio_example.json"
        plan = lab.read(path)
        assert plan["region"] == "台湾" and plan["role_mode"] == "host"
        count = len(re.findall(r"^镜头 [0-9]+", plan["video_prompt"], flags=re.M))
        studio.extend(
            [
                "## " + plan["skeleton_short_tag"] + f" · {plan['duration']} 秒 · {count} 镜",
                plan["title"],
                "### 口播",
                plan["copywriting"],
                "### 分镜和完整视频提示词",
                plan["video_prompt"],
            ]
        )
    intro = "\n\n" + "　|　".join(navigation) + "　|　[花花两条制作台样稿](花花两条制作台样稿.md)\n\n"
    packet = packet.replace("\n\n锦蝉珠宝", intro + "锦蝉珠宝", 1)
    for i, (name, t1, _, t2, _, _) in enumerate(comparison.CUES, 1):
        paths = []
        for k, sec in zip(comparison.CUTS, [t1, t2]):
            file = frames / f"{i:02}-{k}.jpg"
            if not file.exists():
                subprocess.run(
                    [
                        media._binary("ffmpeg"),
                        "-nostdin",
                        "-v",
                        "error",
                        "-ss",
                        str(sec),
                        "-i",
                        str(lab.source(k)),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=270:-2",
                        "-q:v",
                        "2",
                        str(file),
                    ],
                    check=True,
                )
            paths.append(file.relative_to(OUT).as_posix())
        table = f"\n\n| P04 · {t1:.2f} 秒 | N04 · {t2:.2f} 秒 |\n|---|---|\n| ![P04]({paths[0]}) | ![N04]({paths[1]}) |"
        packet = packet.replace("## " + name + "\n", "## " + name + table + "\n", 1)
    (OUT / "长短版对照.md").write_text(packet)
    (OUT / "花花两条制作台样稿.md").write_text("\n\n".join(studio) + "\n")
    for path in OUT.glob("*.md"):
        from urllib.parse import unquote

        for link in re.findall(r"\]\(([^)\n]+)\)", path.read_text()):
            assert (path.parent / unquote(link)).exists(), link
        print(path.name, len(path.read_text()))


if __name__ == "__main__":
    render()

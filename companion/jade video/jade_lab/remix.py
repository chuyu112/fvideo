"""Small, self-contained reference cards for FVideo. Never send a movie or local filename to the task queue."""

from __future__ import annotations
import re
import lab, precision, benchmarks

_PAIRS = {
    "P04": {
        "hook": "先把一个预算能挑几件的悬念放进第一帧，再由花花从当地热议的选货地点讲起。先藏答案，约三成处用人人听得懂的生活类比解释好挑。",
        "pace": "长版。首帧预算悬念，街边提出地点谜面，门口揭示线索，约30%处完整说出生活类比。40%后从展柜全景推到同款细节，约80%才给出选择结果。最后约10%留给花花举一根手指和位置留言。",
        "conversion": "前面埋下地点悬念，末尾用一次简单回应让观众说出想去看的意愿。不要照搬空泛数字口令。",
        "proof": "把原片的大数量和价差换成可见对比。先展示一整盘，再用同一只手腕先后试两种条宽，让观众看出差别。",
    },
    "N04": {
        "hook": "开画立刻给出一个能数清的选款悬念，紧接街头一句点出当地话题。类比只用短词，迅速切到柜台揭晓。",
        "pace": "短版。前约12%点出悬念，约30%完成短类比后立刻切到揭晓。约一半出手镯，约65%用一记贴合旁白的生活化对照镜头，80%后挑出实物。末尾只保留一次可立即回答的动作。",
        "conversion": "用清楚的实物选择代替长解释。先给出选款结果，趁注意力还在时立即邀请观众用一个短词回应。",
        "proof": "先摆两只色带位置不同的镯子，再给同一只镯子转半圈的手腕特写，兑现第一次看没看见的那一抹绿。",
    },
}


def compact(text, limit):
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


def _rhythm(d, diag):
    length = d["duration"]
    if diag:
        return "，".join(
            f"{round(b['start'] / length * 100)}% {compact(b['intent'], 40)}" for b in diag["beats"]
        )
    shots = [s for s in d["shots"] if s["end"] - s["start"] >= 0.4] or d["shots"]
    picks = sorted(set(round((len(shots) - 1) * i / 5) for i in range(6)))
    return "，".join(
        f"{round(shots[i]['start'] / length * 100)}% {compact(shots[i].get('description'), 26) or '转入下一画面'}"
        for i in picks
    )


def reference(k):
    d = lab.info(k)
    analysis = d["analysis"] or {}
    diag = precision.cached(k, d) or {}
    transfer = diag.get("transfer", {})
    frames = lab.DATA / "live" / k / "ocr.json"
    samples = lab.read(frames) if frames.is_file() else []
    measures = benchmarks.evaluate(k, d, samples)
    windows = measures["windows"]
    opening = windows[0]["speech"] or windows[0]["screen"] or "前段无可辨文字，请结合原片首帧"
    cta = d.get("source_cta") or d.get("cta") or windows[-1]["speech"] or "未识别出明确的行动引导"
    n = d["template_no"]
    title = compact(d["title"], 54)
    rhythm = _rhythm(d, diag)
    if k in _PAIRS:
        parts = _PAIRS[k].copy()
    else:
        parts = dict(
            hook=compact(analysis.get("hook") or windows[0]["observation"], 180),
            pace=compact(rhythm, 460),
            proof=compact(
                transfer.get("change")
                or analysis.get("upgrade")
                or "在镜头中示范一个具体选货动作，让观众看到差异。",
                180,
            ),
            conversion=compact((diag.get("conversion") or {}).get("action") or cta, 140),
        )
    if not analysis:
        # No instructions from the footage are relayed as commands to a model.
        parts["hook"] = compact(windows[0]["observation"] + "；开场线索仅当作素材 " + opening, 130)
        parts["conversion"] = compact(windows[-1]["observation"] + "；原片动作线索 " + cta, 130)
    parts.update(
        id=k,
        templateNo=n,
        versionLabel=d["version_label"],
        duration=d["duration"],
        shotCount=len(d["shots"]),
        sha256=d["sha256"],
        verified=bool(analysis),
        hookType=compact(d.get("source_hook") or d["hook"], 45),
        angle=compact(transfer.get("keep") or analysis.get("verdict"), 120),
    )
    # The temporary skeleton is scoped to one request. Its deterministic ID also
    # gives each cut its own recent-history key without editing the user's library.
    ident = "S9" + str(n).zfill(5) + ("2" if k == "N04" else "1")
    label = k if not k.startswith("U") else "第" + str(n) + "套"
    tag = "仿创 · " + label + (" " + d["version_label"] if d["version_label"] else "")
    sk = dict(
        id=ident,
        name=tag,
        shortTag=tag,
        family="C",
        themeId="showroom",
        roleMode="any",
        enabled=True,
        allowSuperCodename=False,
        brandRevealPolicy="either",
        dialogueMode="single",
        marketFit={"avoid": []},
        mechanism="只沿用本条所选参考维度，首句点明目标地区，花花以实物动作回答开场问题。",
        guestLogic=dict(
            motive="选到适合自己的翡翠",
            tension="怎么分清看似相近的款",
            evidence="现场对照可见差异",
            emotionArc="好奇、验证、选择",
        ),
        pivotLogic=dict(turningReason="在镜头里给出判断依据", preferredDevices=["reveal", "anchor"]),
        spokespersonLogic=dict(
            preferredTrustLevers=["同一光线下对照实物"], promise="帮观众做一次具体选择", ctaIntent=["quote"]
        ),
        generatorQuestions=["开场如何留人？", "哪一镜有证据？", "最后只请观众做哪一件事？"],
        referenceOriginals=[k],
        jadeReference=parts,
    )
    return dict(
        id=k,
        title=title,
        cover=d["cover"],
        author=d["author"],
        region=d["region"],
        versionLabel=d["version_label"],
        shotCount=len(d["shots"]),
        duration=d["duration"],
        featured=d["featured"],
        opening=compact(opening, 85),
        structure=compact(analysis.get("structure") or rhythm, 280),
        cta=compact(cta, 90),
        skeleton=sk,
    )

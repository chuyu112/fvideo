"""Progressive local evidence and GPT review for the shared FVideo reference library."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import math, re, threading
import benchmarks, lab, live_frames, media, precision, reason, reports


def folder(k):
    if not re.fullmatch(r"(?:[PZNO]\d\d|U[a-f0-9]{16})", k):
        raise KeyError(k)
    return lab.DATA / "live" / k


_TIMELINE_LOCK = threading.Lock()


def read_timeline(k):
    """Lazily build dense data outside the polling/SSE snapshot and the GPT payload."""
    import timeline
    path = lab.source(k)
    dest = folder(k) / "timeline.json"
    with _TIMELINE_LOCK:
        stat = path.stat()
        key = [1, stat.st_size, stat.st_mtime_ns, lab.read(lab.MEDIA / k / "visual.json")["sha256"]]
        try:
            cached = lab.read(dest)
            if cached["key"] == key:
                return cached["result"]
        except (OSError, KeyError, TypeError, ValueError):
            pass
        result = timeline.measure(path)
        lab.save(dest, dict(key=key, result=result))
        return result


def _notes(k, duration):
    """Optional listening notes only apply to the reviewed source, never to a new cut."""
    path = folder(k) / "notes.json"
    if not path.is_file():
        return None
    try:
        data = lab.read(path)
        if data["sha256"] != lab.read(lab.MEDIA / k / "visual.json")["sha256"]:
            return None
        beats = []
        for row in data["beats"]:
            start = float(row["start"])
            if math.isfinite(start) and 0 <= start < duration:
                beats.append(dict(start=start, name=str(row["name"]), text=str(row["text"])))
        if beats:
            return dict(summary=str(data["summary"]), beats=beats, transcript=str(data.get("transcript", "")))
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        pass
    return None


def read_snapshot(k, active=None):
    record = lab.read(folder(k) / "snapshot.json")
    if record["status"] == "running" and active is not None and record["job"] not in active:
        record.update(status="error", stage="error", message="上次分析中断。可重新分析，或重新导入原文件继续。")
    if record.get("in_library") and record.get("duration"):
        notes = _notes(k, record["duration"])
        if notes:
            record["notes"] = notes
            if notes["transcript"]:
                record["corrected"] = notes["transcript"]
    return record


def recent(active):
    files = sorted((lab.DATA / "live").glob("*/snapshot.json"), key=lambda p: -p.stat().st_mtime_ns)
    items = []
    keys = (
        "id title cover created job status progress stage message deep version in_library template_no".split()
    )
    for p in files:
        try:
            record = read_snapshot(p.parent.name, active)
        except (KeyError, FileNotFoundError, ValueError):
            continue
        items.append({k: record.get(k) for k in keys})
    return sorted(items, key=lambda r: r["created"], reverse=True)[:30]


def media_fields(d):
    keys = "title video cover duration has_audio shots transcript transcript_source analysis draft corrected model source_prompt source_cta template_no template_id version_label".split()
    return dict(
        {key: d.get(key) for key in keys}, in_library=True, checks=benchmarks.transcript_checks(d["id"], d)
    )


def frame_fields(k, frames):
    return dict(
        frames=[dict(f, image=f"/live-frame/{k}/{f['image']}") for f in frames],
        ocr=live_frames.unique_lines(frames),
    )


class Session:
    def __init__(self, k, deep, meta=None):
        self.k = k
        self.meta = meta
        self.deep = deep
        self.path = lab.UPLOADS / k / meta["path"] if meta else lab.source(k)
        self.root = folder(k)
        self.dest = self.root / "snapshot.json"
        data = dict(
            id=k,
            deep=deep,
            in_library=False,
            created=datetime.now().isoformat(timespec="milliseconds"),
            title=meta["title"] if meta else lab.base(k)["title"],
            duration=0,
            has_audio=None,
            frames=[],
            ocr=[],
            transcript="",
            transcript_source="",
            shots=[],
            windows=[],
            metrics=[],
            signals=[],
            matches=[],
            tips=[],
            warnings=[],
            analysis=None,
            draft=None,
            diagnosis=None,
            corrected="",
            model="",
            source_prompt="",
            source_cta="",
            video="",
            cover="",
            template_no=None,
        )
        if not meta or (lab.UPLOADS / k / "meta.json").is_file():
            d = lab.info(k)
            data.update(media_fields(d), diagnosis=precision.cached(k, d))
        self.state = data

    def publish(self, job, patch=None):
        # Written before sending the SSE version, including the very first and last event.
        if patch:
            self.state.update(patch)
        self.state.update(job)
        lab.save(self.dest, self.state)

    def sample(self, hdr, progress):
        cached = self.root / "ocr.json"
        target = self.root / "frames"

        def notify(frames):
            if not frames:
                return
            fields = frame_fields(self.k, frames)
            fields.update(benchmarks.evaluate(self.k, hdr, frames, complete=False))
            if not self.state["video"]:
                fields["cover"] = fields["frames"][0]["image"]
            progress(12, "实帧与屏幕文字更新中", patch=fields, frame_update=True)

        if cached.exists():
            rows = lab.read(cached)
            if rows and all((target / r["image"]).is_file() for r in rows):
                notify(rows)
                return rows, ""
        rows = live_frames.extract(self.path, target, hdr["duration"], notify)
        status = live_frames.ocr_status()
        if status.get("available"):
            lab.save(cached, rows)
        return rows, ("" if status.get("available") else status.get("message", "未能识别画面文字"))

    def run(self, progress):
        k = self.k
        try:
            hdr, _ = media._probe(self.path)
            progress(
                5,
                "已确认视频和音轨，开始提取画面",
                stage="frames",
                patch={key: hdr[key] for key in ("duration", "has_audio")},
            )

            def stage(p, label):
                if p < 5:
                    return
                patch = {}
                if p == 52:
                    visual = lab.read(lab.MEDIA / k / "visual.json")
                    patch["shots"] = [
                        dict(s, image=f"/frame/{k}/{s['image']}", description="") for s in visual["shots"]
                    ]
                progress(6 + round(0.50 * p), label, stage="transcript" if p >= 60 else "frames", patch=patch)

            with ThreadPoolExecutor(max_workers=1) as render:
                sampling = render.submit(self.sample, hdr, progress)
                mp = lab.MEDIA / k / "media.json"
                measured = lab.read(mp) if mp.exists() else {}
                if (
                    not measured
                    or measured.get("transcript_source") == "语音识别未完成"
                    or not all((mp.parent / s["image"]).exists() for s in measured.get("shots", []))
                ):
                    measured = media.analyze(self.path, k, stage)
                if self.meta:
                    lab.register(self.meta)
                d = lab.info(k)
                progress(57, "已对齐口播和分镜，正在核对画面文字", stage="transcript", patch=media_fields(d))
                try:
                    frames, ocr_warning = sampling.result()
                except (OSError, RuntimeError, ValueError):
                    frames, ocr_warning = [], "补充抽帧不可用，仍可查看逐镜画面和录音转写。"
        except Exception:
            if self.meta and not (lab.UPLOADS / k / "meta.json").exists():
                self.path.unlink(missing_ok=True)
            raise
        progress(60, "正在与原库 96 条实测数据逐项对照", stage="compare")
        score = benchmarks.evaluate(k, measured, frames)
        warnings = list(
            dict.fromkeys([*d["warnings"], *score["warnings"], *([ocr_warning] if ocr_warning else [])])
        )
        partial = dict(score, **frame_fields(k, frames))
        partial["warnings"] = warnings
        evidence = dict(score, frames=frames)
        progress(64, "分段、相似样片和单项改法已就绪", stage="compare", patch=partial)
        if not self.deep:
            return {}
        progress(65, "本地拆解完成，等待 GPT 复核", stage="gpt")
        return lambda update: self.review(update, evidence, warnings)

    def review(self, progress, evidence, warnings):
        # Continue on a separate queue, so a long GPT call cannot delay the
        # first frame or speech recognition of another uploaded video.
        k = self.k
        d = lab.info(k)
        if not d["analysis"]:

            def review_progress(p, label):
                progress(66 + round((p - 64) * 0.56), label, stage="gpt")

            for attempt in range(2):
                try:
                    reason.review([k], review_progress, evidence=evidence)
                    break
                except ValueError:
                    if attempt:
                        raise
                    progress(83, "核对逐镜说明和新稿时长", stage="gpt")
            d = lab.info(k)
        if any(s["description"].startswith("未纳入 GPT 抽样") for s in d["shots"]):

            def report(done, total):
                progress(
                    84 + round(4 * done / total),
                    f"逐镜核对画面 {done}/{total}",
                    stage="gpt",
                    patch=media_fields(lab.info(k)),
                )

            precision.finish_shots(k, report)
            d = lab.info(k)
            warnings = [t for t in warnings if not t.startswith(("全片测得 ", "逐镜复核完成 "))]
        progress(
            88,
            "已核对原片与花花改进稿，复查各时间段",
            stage="gpt",
            patch=dict(media_fields(d), warnings=list(dict.fromkeys(d["warnings"] + warnings))),
        )
        result = precision.diagnose(k, evidence, lambda p, label: progress(p, label, stage="gpt"))
        progress(99, "逐段复核与单变量试拍方案已保存", stage="gpt", patch={"diagnosis": result})
        return {}


def export(k):
    s = read_snapshot(k)
    L = [
        f"# {s['title']} · 爆款实时拆解",
        f"{k}　{float(s['duration']):.3f} 秒　{s['message']}",
        "实测画面、识别文字和 GPT 判断分开记录。未提供播放、留存或转化后台数据。",
        *s["warnings"],
    ]
    if s.get("notes"):
        notes = s["notes"]
        L += ["## 本片核听笔记", notes["summary"]]
        L += [f"**{b['start']:.3f} 秒　{b['name']}**　{b['text']}" for b in notes["beats"]]
        if notes["transcript"]:
            L += ["## 原声核听稿", notes["transcript"]]
    if s["metrics"]:
        L += ["## 原片与 96 条基准的对照", "| 项目 | 本片 | 基准中位数 | 口径 |\n|---|---|---|---|"]
        for v in s["metrics"]:

            def fmt(n):
                return "—" if n is None else str(n) + v["unit"]

            L[-1] += f"\n| {v['name']} | {fmt(v['value'])} | {fmt(v['baseline'])} | {v['note']} |"
    for w in s["windows"]:
        L.extend(
            [
                f"## {w['name']} · {w['start']}–{w['end']} 秒",
                "机转　" + (w["speech"] or "—"),
                "画面文字　" + (w["screen"] or "—"),
                w["observation"],
            ]
        )
    if s.get("checks"):
        L += ["## 口播逐词核对", "差异按原始机转时刻定位，校订仅供参考，请回听确认。"]
        L += [
            f"{row['time']:.2f} 秒　机转「{row['heard']}」 → 校订「{row['corrected']}」" for row in s["checks"]
        ]
    if s["signals"]:
        L += ["## 时间线信号"] + [
            f"{v['time']} 秒　{v['name']}　{v['text']}。{v['note']}" for v in s["signals"]
        ]
    if s["matches"]:
        L += ["## 可回看的参考片"] + [f"{v['id']}　{v['title']}　{v['reason']}" for v in s["matches"]]
    if s["tips"]:
        L += ["## 试改建议", *s["tips"]]
    if s.get("diagnosis"):
        diag = s["diagnosis"]
        for b in diag["beats"]:
            L += [
                f"### {b['start']}–{b['end']} 秒",
                b["evidence"],
                "留人理由　" + b["intent"],
                "可能流失　" + b["risk"],
                "改拍　" + b["edit"],
            ]
        for title, key, labels in [
            ("行动路径", "conversion", ["承诺", "实证", "阻力", "动作"]),
            ("花花如何借鉴", "transfer", ["保留", "改变", "避开"]),
            ("单变量试拍", "test", ["假设", "A 版", "B 版", "评估"]),
        ]:
            L += ["## " + title] + [
                label + "　" + diag[key][name]
                for label, name in zip(labels, precision.SCHEMA["properties"][key]["required"])
            ]
    if s["in_library"]:
        L.append(reports.case_md(lab.info(k)))
    return "\n\n".join(L) + "\n"

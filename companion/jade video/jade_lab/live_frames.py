"""Progressive time-based sampling and local Apple Vision OCR for long takes."""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import queue
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

ROOT = Path(__file__).resolve().parent
BIN = ROOT / "data" / "bin"
SOURCE = ROOT / "live_ocr.swift"
_SLOTS = threading.BoundedSemaphore(2)
_STATUS = threading.local()
_LINE = re.compile(r"\[Parsed_showinfo_\d+ [^]]*\]\s+n:\s*\d+\s+pts:\s*-?\d+\s+pts_time:(\S+)")
_ZH = re.compile(r"[\u3400-\u9fff]")


def _targets(seconds):
    # Look at the opening more closely, then cover the body and the final CTA.
    edges = [0.0, 0.52, 1.46, 2.58, 3.68, 4.94, 6.22, 7.46]
    body = max(0.0, seconds-10.3)
    count = min(30, math.ceil(body / 1.65))
    edges += [8 + (i + .5) * body / count for i in range(count)]
    edges += [seconds-2.24, seconds-1.22, seconds-.24]
    chosen = []
    for t in sorted(round(t, 3) for t in edges if 0 <= t < seconds):
        if not chosen or t-chosen[-1] >= .22:
            chosen.append(t)
    return chosen


def _command(path, duration):
    ffmpeg = shutil.which("ffmpeg") or str(Path.home()/".local/bin/ffmpeg")
    # Threshold crossings rather than a fixed fps keep actual presentation
    # timestamps, skip missing frames in sparse streams and avoid duplicates.
    times = _targets(duration)
    expr = "eq(n,0)" + "".join(f"+gte(t,{t})*lt(prev_pts*TB,{t})" for t in times[1:])
    vf = (f"setpts=PTS-STARTPTS,select='{expr}',"
          "scale=w='min(iw,1024)':h='min(ih,1024)':"
          "force_original_aspect_ratio=decrease:flags=bicubic,setsar=1,showinfo")
    return [ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-v", "info",
            "-threads", "3", "-filter_threads", "1", "-protocol_whitelist", "file",
            "-i", str(path), "-map", "0:V:0", "-an", "-sn", "-dn", "-t", str(duration),
            "-vf", vf, "-vsync", "0", "-q:v", "3", "-threads", "1",
            "-atomic_writing", "1", "f%03d.jpg"]


@contextmanager
def _locked_folder(folder):
    # No lock files to clean up after a cancelled task.
    folder.mkdir(parents=True, exist_ok=True)
    fd = os.open(folder, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _pull(path, folder, duration, events, pending):
    # showinfo is logged before JPEG encoding. Publish each file only after the
    # image muxer has atomically renamed it, including the flush at EOF.
    stamps = []
    published = 0
    with tempfile.TemporaryDirectory(dir=folder) as staging:
        def emit_ready():
            nonlocal published
            while published < len(stamps):
                name = f"f{published+1:03d}.jpg"
                src = Path(staging)/name
                if not src.is_file():
                    break
                os.replace(src, folder/name)
                item = dict(time=stamps[published], image=name, text="", confidence=0.0)
                events.put(("frame", item))
                pending.put((published, name))
                published += 1

        with subprocess.Popen(_command(path, duration), cwd=staging,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                              text=True, errors="replace") as proc:
            timer = threading.Timer(max(45, duration*1.5), proc.kill)
            timer.daemon = True
            timer.start()
            try:
                for line in proc.stderr:
                    match = _LINE.search(line)
                    if match:
                        t = round(float(match[1]), 3)
                        if 0 <= t < duration:
                            stamps.append(t)
                        emit_ready()
                rc = proc.wait()
                emit_ready()
            finally:
                timer.cancel()
                if proc.poll() is None:
                    proc.kill()
            if rc or not published or published != len(stamps):
                raise ValueError("未能完整提取画面，请检查视频是否可解码。")


def _binary_name():
    identity = SOURCE.read_bytes() + platform.machine().encode() + platform.mac_ver()[0].encode()
    return BIN / ("live-ocr-" + hashlib.sha256(identity).hexdigest()[:16])


def _compile():
    if sys.platform != "darwin":
        raise RuntimeError("此系统没有 Apple Vision，已保留实帧。")
    with _locked_folder(BIN):
        exe = _binary_name()
        if os.access(exe, os.X_OK):
            return exe
        compiler = shutil.which("swiftc")
        if not compiler:
            raise RuntimeError("本机缺少 Swift 编译工具，已保留实帧。")
        with tempfile.TemporaryDirectory(dir=BIN) as tmp:
            out = Path(tmp)/"live-ocr"
            subprocess.run([compiler, "-swift-version", "5", str(SOURCE), "-o", str(out)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           check=True, timeout=60)
            os.replace(out, exe)
        return exe


def ocr_status():
    """Last extraction's Vision status on this thread, or a preflight check."""
    if hasattr(_STATUS, "result"):
        return dict(_STATUS.result)
    ready = (sys.platform == "darwin" and SOURCE.is_file()
             and (os.access(_binary_name(), os.X_OK) or bool(shutil.which("swiftc"))))
    return dict(available=ready, message="本机可尝试画面识别" if ready else "本机无法使用 Apple Vision")


def _key(text):
    # Keep numbers, currency signs and punctuation within a price intact.
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).casefold()).strip("。！？!?,，；;")


def unique_lines(items):
    """Chronological first appearances, without repeated titles or subtitles."""
    seen = set()
    result = []
    for item in items:
        for line in item.get("text", "").splitlines():
            key = _key(line)
            if key and key not in seen:
                seen.add(key)
                result.append(line.strip())
    return result


def _text(lines):
    # Vision includes logos and background signs. Favour legible subtitle-sized
    # rows, keeping the original writing system, dates and prices unchanged.
    kept = []
    for row in lines:
        text = row["text"].strip()
        score = max(0.0, min(1.0, float(row["confidence"])))
        subtitle = .49 <= row["y"] <= .96
        if score < .25 or not any(ch.isalnum() for ch in text):
            continue
        if score < .45 and row["height"] < (.032 if subtitle else .05):
            continue
        if score < .45 and len(_key(text)) < 3 and not _ZH.search(text) and not text.isdigit():
            continue
        group = 0 if subtitle and _ZH.search(text) else 1 if subtitle else 2
        kept.append((group, round(row["y"]*60), row["x"], text, score))
    seen = set()
    selected = []
    for _, _, _, text, score in sorted(kept):
        key = _key(text)
        if key and key not in seen:
            seen.add(key)
            selected.append((text, score))
        if len(selected) == 8:
            break
    if not selected:
        return "", 0.0
    return ("\n".join(text for text, _ in selected),
            round(sum(score for _, score in selected)/len(selected), 3))


def _scan(folder, events, pending):
    seen = {}
    success = failed = 0
    exe = _compile()
    with _SLOTS, subprocess.Popen([str(exe)], cwd=folder, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            while True:
                entry = pending.get()
                if entry is None:
                    break
                index, name = entry
                digest = hashlib.sha256((folder/name).read_bytes()).digest()
                if digest not in seen:
                    proc.stdin.write((name+"\n").encode("ascii"))
                    proc.stdin.flush()
                    # A first system-level model load can take tens of seconds.
                    # Frame publication continues independently while this waits.
                    if not select.select([proc.stdout], [], [], 45 if not seen else 8)[0]:
                        raise RuntimeError("本机画面识别超时，已保留实帧。")
                    raw = json.loads(proc.stdout.readline())
                    if raw["failed"]:
                        failed += 1
                        continue
                    seen[digest] = _text(raw["lines"])
                text, confidence = seen[digest]
                success += 1
                events.put(("ocr", (index, text, confidence)))
        finally:
            if proc.poll() is None:
                proc.kill()
    if failed:
        return dict(available=bool(success), message=f"{failed} 帧未能识别，实帧已保留。")
    return dict(available=True, message="Apple Vision 本地识别完成")


def extract(path: Path, folder: Path, duration: float, progress=lambda items: None) -> list[dict]:
    """Save sampled JPEGs and report independent, ordered snapshots.

    OCR never blocks first-frame feedback. The callback runs on the caller's
    thread. Read ocr_status() there after return to distinguish no text from
    unavailable OCR. A folder belongs to one clip and may be safely retried.
    """
    duration = float(duration)
    if not 0 < duration <= 300:
        raise ValueError("请提供不超过 300 秒的有效视频。")
    folder = Path(folder).resolve()
    path = Path(path).resolve(strict=True)
    items = []
    events = queue.Queue()
    pending = queue.Queue()
    _STATUS.result = dict(available=False, message="正在准备画面识别")

    def decode():
        try:
            _pull(path, folder, duration, events, pending)
        finally:
            pending.put(None)
            events.put(("done", "frames"))

    def scan():
        try:
            return _scan(folder, events, pending)
        except RuntimeError as exc:
            return dict(available=False, message=str(exc))
        except Exception:
            return dict(available=False, message="本机画面识别不可用，已保留实帧。")
        finally:
            events.put(("done", "ocr"))

    def notify():
        progress([row.copy() for row in items])

    with _locked_folder(folder), ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {"frames": pool.submit(decode), "ocr": pool.submit(scan)}
        while tasks:
            kind, value = events.get()
            if kind == "frame":
                items.append(value)
                if len(items) == 1 or len(items) % 4 == 0:
                    notify()
            elif kind == "ocr":
                i, text, confidence = value
                items[i].update(text=text, confidence=confidence)
                if i == 0 or (i+1) % 3 == 0:
                    notify()
            else:
                result = tasks.pop(value).result()
                if value == "ocr":
                    _STATUS.result = result
                if items:
                    notify()
    return items

#!/bin/bash
# Synthetic fixtures only. Use short noise bursts to measure audio timing and gain.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
helper="${1:-$root/macos/.build/editroom/DerivedData/Build/Products/Release/Editroom.app/Contents/MacOS/Editroom}"
test -x "$helper"
python3 - "$helper" <<'PY'
import array
import json
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

helper = Path(sys.argv[1]).resolve()

def run(*args, expected=0):
    result = subprocess.run(args, capture_output=True, timeout=90, env=env)
    if result.returncode != expected:
        raise RuntimeError(f"{args!r} returned {result.returncode}: {result.stderr.decode(errors='replace')}")
    return result.stdout if expected == 0 else result.stderr.decode(errors="replace")

def frame(path, second):
    return run("ffmpeg", "-v", "error", "-ss", str(second), "-i", path,
               "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-")

def level(path, second):
    pcm = run("ffmpeg", "-v", "error", "-ss", str(second), "-i", path, "-t", "0.1",
              "-ac", "1", "-ar", "48000", "-f", "s16le", "-")
    samples = array.array("h", pcm)
    assert len(samples) >= 4600
    return (sum(x*x for x in samples) / len(samples)) ** 0.5

def check_video(path, audio):
    meta = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-of", "json", path))
    streams = {s["codec_type"]: s for s in meta["streams"]}
    assert ("audio" in streams) == audio, streams
    video = streams["video"]
    assert (video["width"], video["height"]) == (360, 640)
    assert abs(float(video["duration"]) - 2) < 0.1

with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp).resolve()
    env = dict(os.environ, HOME=str(base), CFFIXED_USER_HOME=str(base))
    run(helper, "--fvideo-render", expected=64)
    for audio in (False, True):
        folder = base / "staging"
        folder.mkdir()
        src = folder / "素材 01.mp4"
        options = ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2", "-c:a", "aac"] if audio else ["-an"]
        run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=360x640:r=24:d=2",
            *options, "-c:v", "libx264", src)
        srt = folder / "字幕.srt"
        srt.write_text("1\n00:00:00,500 --> 00:00:01,500\n翡翠 EDITROOM\n", encoding="utf-8")
        room = folder / "任务.room"
        run(helper, "--fvideo-project", src, room, "--srt", srt)
        original = (src.read_bytes(), room.read_bytes())
        # The recorded absolute URL is obsolete, so the relative URL must work.
        moved = folder.rename(base / ("静音轨" if audio else "无音轨"))
        room, src = moved / room.name, moved / src.name
        output = moved / "成片.mp4"
        run(helper, "--fvideo-render", room, output)
        check_video(output, audio)
        assert max(frame(output, 0.2)) < 64
        assert max(frame(output, 1.0)) > 140, "Subtitle was not visible"
        assert max(frame(output, 1.8)) < 64
        assert original == (src.read_bytes(), room.read_bytes())
        saved = output.read_bytes()
        assert "已存在" in run(helper, "--fvideo-render", room, output, expected=1)
        assert output.read_bytes() == saved
        if not audio:
            english = moved / "english.srt"
            english.write_text("1\n00:00:00,000 --> 00:00:01,000\nWWW\n\n"
                               "2\n00:00:01,000 --> 00:00:02,000\n" + " ".join(["WWW"] * 8))
            english_room, rendered = moved / "english.room", moved / "english.mp4"
            run(helper, "--fvideo-project", src, english_room, "--srt-en", english)
            run(helper, "--fvideo-render", english_room, rendered)

            def line_heights(t):
                pixels = frame(rendered, t)
                occupied = [y for y in range(640) if max(pixels[360*y:360*(y+1)]) > 150]
                assert occupied and occupied[-1] < 635
                runs = []
                for y in occupied:
                    if not runs or y > runs[-1][-1] + 1:
                        runs.append([])
                    runs[-1].append(y)
                return list(map(len, runs))

            short, long = line_heights(0.5), line_heights(1.5)
            assert len(short) == 1 and len(long) >= 2, (short, long)
            assert all(abs(h - short[0]) <= 1 for h in long), (short, long)
        if audio:
            # A still replaces the second half. The two noise bursts in the
            # external recording must not move or disappear after insertion.
            still, wav = moved / "插图.png", moved / "补录.wav"
            run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=360x640",
                "-frames:v", "1", still)
            run("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=r=48000:d=2:a=0.08:seed=21",
                "-af", "volume='between(t,0.2,0.6)+between(t,1.2,1.6)':eval=frame", wav)
            doc = json.loads(room.read_bytes())
            p = doc["project"]
            video, sound = p["clips"][:2]
            picture, recording = str(uuid.uuid4()), str(uuid.uuid4())
            for file, uid, kind in [(still, picture, "image"), (wav, recording, "audio")]:
                p["assets"].append(dict(id=uid, name=file.stem, kind=kind, path=str(file),
                                        width=360, height=640, duration=2, fps=0, hasAudio=kind=="audio"))
            video.pop("linkID", None)
            sound.pop("linkID", None)
            video["duration"] = 1
            sound["assetID"] = recording
            p["clips"].append(dict(video, id=str(uuid.uuid4()), kind="image", assetID=picture, start=1))
            mixed = moved / "复合.room"
            mixed.write_text(json.dumps(doc))
            movie = moved / "复合.mp4"
            run(helper, "--fvideo-render", mixed, movie)
            check_video(movie, True)
            late = frame(movie, 1.8)
            assert max(frame(movie, 0.2)) < 64 and sum(late) / len(late) > 192
            before, after = level(movie, 0.35), level(movie, 1.35)
            assert min(before, after) > 200 and level(movie, 0.85) < 5, (before, after)
            track = next(t for t in p["audioTracks"] if t["id"] == sound["trackID"])
            track["gainDB"] = -12
            mixed.write_text(json.dumps(doc))
            quiet = moved / "降低音量.mp4"
            run(helper, "--fvideo-render", mixed, quiet)
            ratio = level(quiet, 1.35) / after
            assert 0.20 < ratio < 0.31, ratio
            track["muted"] = True
            mixed.write_text(json.dumps(doc))
            muted = moved / "静音.mp4"
            run(helper, "--fvideo-render", mixed, muted)
            if run("ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                   "-of", "csv=p=0", muted).strip():
                assert level(muted, 0.35) < 5 and level(muted, 1.35) < 5
        src.rename(moved / "离线.mp4")
        missing = moved / "缺少素材.mp4"
        assert "素材缺失" in run(helper, "--fvideo-render", room, missing, expected=1)
        assert not missing.exists() and not list(moved.glob(".render-*"))
    bad = base / "broken.room"
    bad.write_text("{}")
    run(helper, "--fvideo-render", bad, base / "broken.mp4", expected=1)
    assert not (base / "broken.mp4").exists()

print("PASS: Editroom MP4, timed captions, stills, external audio timing, gain, mute, no overwrite and missing media")
PY

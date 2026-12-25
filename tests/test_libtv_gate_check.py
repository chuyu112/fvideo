import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.gate_check import check

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffprobe") and shutil.which("ffmpeg")), reason="requires ffmpeg and ffprobe"
)


def _clip(path, *, video=True, audio=True, audio_duration=5, effect=""):
    args = ["ffmpeg", "-nostdin", "-v", "error"]
    if video:
        args.extend(["-f", "lavfi", "-i", "color=c=black:s=480x854:r=25:d=5"])
    if audio:
        args.extend(["-f", "lavfi", "-i", f"anoisesrc=d={audio_duration}:a=0.24:seed=42{effect}"])
    if path.suffix == ".mp4":
        args.extend(["-c:a", "aac", "-b:a", "192k"])
    else:
        args.extend(["-c:a", "pcm_s16le"])
    subprocess.run([*args, "-c:v", "libx264", "-preset", "ultrafast", str(path)], check=True)
    return path


def test_delivery_cli_and_one_frame_tolerance(tmp_path):
    path = _clip(tmp_path / "测试 短片.mp4")
    command = [sys.executable, str(Path(__file__).parents[1] / "scripts/gate_check.py"), str(path)]
    command.extend(["--width", "480", "--height", "854", "--duration-ms"])
    good = subprocess.run([*command, "5000"], capture_output=True, text=True, check=True)
    report = json.loads(good.stdout)
    assert report["ok"] and report["video_ms"] == 5000 and report["max_silence_s"] == 0
    assert -16 <= report["lufs"] <= -12 and report["true_peak_dbtp"] <= -1
    assert check(path, duration_ms=5040)["ok"]
    bad = subprocess.run([*command, "5041"], capture_output=True, text=True)
    assert bad.returncode == 1 and not json.loads(bad.stdout)["ok"]
    assert not check(path, width=854, height=480)["ok"]


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"audio": False}, "missing audio"),
        ({"video": False}, "missing video"),
        ({"audio_duration": 4.49}, "duration difference"),
        ({"effect": ",volume=0"}, "silence"),
        ({"effect": r",volume=0:enable=gte(t\,1.6)"}, "silence"),
        ({"effect": ",volume=0.4"}, "loudness"),
        ({"effect": ",volume=1.6"}, "loudness"),
        ({"effect": r",volume=4:enable=lt(t\,0.02)"}, "true peak"),
    ],
)
def test_rejected_media(tmp_path, kwargs, error):
    report = check(_clip(tmp_path / "bad.mov", **kwargs))
    assert not report["ok"] and any(error in e for e in report["errors"]), report


def test_allowed_limits(tmp_path):
    path = _clip(tmp_path / "ok.mov", audio_duration=4.5, effect=",atrim=duration=1.5,apad=pad_dur=3")
    report = check(path)
    assert report["ok"] and report["av_delta_ms"] == 500 and report["max_silence_s"] == 3, report


def test_invalid_files(tmp_path):
    invalid = tmp_path / "invalid.mp4"
    assert not check(invalid)["ok"]
    invalid.touch()
    assert not check(invalid)["ok"]
    invalid.write_bytes(b"broken")
    assert not check(invalid)["ok"]

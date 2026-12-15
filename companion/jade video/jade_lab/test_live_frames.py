"""Offline smoke tests. Videos are generated in a private temporary directory."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if __package__:
    from . import live_frames as live
else:
    import live_frames as live

FFMPEG = shutil.which("ffmpeg") or str(Path.home()/".local/bin/ffmpeg")
FFPROBE = shutil.which("ffprobe") or str(Path.home()/".local/bin/ffprobe")


def _encode(*args):
    subprocess.run([FFMPEG, "-v", "error", "-nostdin", "-threads", "2",
                    *map(str, args)], check=True, timeout=30)


def _streams(path):
    output = subprocess.check_output([FFPROBE, "-v", "error", "-show_streams",
                                     "-of", "json", str(path)], timeout=10)
    return json.loads(output)["streams"]


class LiveFramesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.out = self.tmp/"取帧 01"

    def _movie(self, seconds, rate=25, vf=None):
        path = self.tmp/"无声素材.mp4"
        args = ["-f", "lavfi", "-i", f"color=c=black:s=720x480:r={rate}:d={seconds}"]
        if vf:
            args += ["-vf", vf]
        _encode(*args, "-c:v", "libx264", "-an", path)
        return path

    def _check(self, folder, items, seconds):
        self.assertTrue(items)
        last = -1.0
        for i, row in enumerate(items):
            self.assertEqual(set(row), {"image", "time", "text", "confidence"})
            self.assertGreater(row["time"], last)
            self.assertLess(row["time"], seconds)
            last = row["time"]
            self.assertEqual(row["image"], f"f{i+1:03d}.jpg")
            image = (folder/row["image"]).read_bytes()
            self.assertEqual(image[:2], b"\xff\xd8")
            self.assertEqual(image[-2:], b"\xff\xd9")
            self.assertTrue(0 <= row["confidence"] <= 1)

    def test_density(self):
        self.assertTrue(15 <= len(live._targets(24)) <= 22)
        for duration in (24, 300):
            stamps = live._targets(duration)
            self.assertGreaterEqual(sum(t < 3 for t in stamps), 3)
            self.assertGreaterEqual(sum(3 <= t < 8 for t in stamps), 3)
            self.assertLess(duration-stamps[-1], .5)
        self.assertTrue(32 <= len(live._targets(300)) <= 44)

    def test_unique(self):
        entries = [{"text": "咖啡\n试喝，\n3.5元"}, {"text": "咖啡\n试 喝\n35元"}]
        self.assertEqual(live.unique_lines(entries), ["咖啡", "试喝，", "3.5元", "35元"])

    @patch.object(live, "_compile", side_effect=RuntimeError("本机 OCR 不可用"))
    def test_unavailable_and_sparse(self, _):
        path = self._movie(24, rate=1)
        items = live.extract(path, self.out, 24)
        self._check(self.out, items, 24)
        self.assertFalse(live.ocr_status()["available"])
        self.assertTrue(all(not r["text"] and not r["confidence"] for r in items))

    @patch.object(live, "_compile", side_effect=OSError())
    def test_rotated_single_frame(self, _):
        path = self._movie(.04)
        rotated = self.tmp/"旋转.mp4"
        _encode("-i", path, "-c:v", "copy", "-metadata:s:v:0", "rotate=90", rotated)
        items = live.extract(rotated, self.out, .04)
        self._check(self.out, items, .04)
        self.assertEqual(len(items), 1)
        stream = _streams(self.out/items[0]["image"])[0]
        self.assertEqual((stream["width"], stream["height"]), (480, 720))

    @patch.object(live, "_compile", side_effect=OSError())
    def test_bad_movie_and_duration(self, _):
        path = self.tmp/"bad.mp4"
        path.write_bytes(b"invalid")
        for duration in (1, 0, float("nan"), 301):
            with self.assertRaises(ValueError):
                live.extract(path, self.out, duration)

    @patch.object(live, "_compile", side_effect=OSError())
    def test_same_folder_concurrent_retry(self, _):
        path = self._movie(2.5)
        with ThreadPoolExecutor(2) as pool:
            a, b = [pool.submit(live.extract, path, self.out, 2.52) for _ in range(2)]
            self.assertEqual(a.result(timeout=8), b.result(timeout=8))
        self._check(self.out, a.result(), 2.52)

    @unittest.skipUnless(sys.platform == "darwin", "Apple Vision")
    def test_silent_caption(self):
        font = "/System/Library/Fonts/STHeiti Medium.ttc"
        if not Path(font).is_file():
            self.skipTest("缺少测试用中文字体")
        vf = ",".join(f"drawtext=fontfile={font}:text='{txt}':fontsize={size}:fontcolor=white:x=(w-tw)/2:y=h*{y}"
                      for txt, size, y in [("第一杯咖啡", 50, .7), ("現在開始試喝", 45, .83)])
        path = self._movie(3, vf=vf)
        self.assertEqual(len(_streams(path)), 1)
        states = []
        result = live.extract(path, self.out, 3, states.append)
        self._check(self.out, result, 3)
        self.assertTrue(live.ocr_status()["available"], live.ocr_status())
        self.assertEqual(states[0][0]["text"], "")
        self.assertEqual(states[-1], result)
        lines = live.unique_lines(result)
        self.assertIn("第一杯咖啡", lines)
        self.assertIn("現在開始試喝", lines)
        self.assertEqual(lines.count("第一杯咖啡"), 1)

    @unittest.skipUnless(sys.platform == "darwin", "Apple Vision")
    def test_source(self):
        path = live.ROOT/"data/mapping.json"
        if not path.exists():
            self.skipTest("缺少项目原片")
        clip = live.ROOT.parent/json.loads(path.read_text())["Z01"]
        if not clip.is_file():
            self.skipTest("缺少项目原片")
        duration = float(_streams(clip)[0]["duration"])
        snapshots = []
        start = time.monotonic()

        def record(items):
            self._check(self.out, items, duration)
            snapshots.append((time.monotonic()-start, items))

        result = live.extract(clip, self.out, duration, record)
        self.assertLess(snapshots[0][0], 2)
        self.assertEqual(snapshots[-1][1], result)
        self.assertEqual(snapshots[0][1][0]["text"], "")
        self.assertTrue(live.ocr_status()["available"], live.ocr_status())
        self.assertGreater(sum(bool(x["text"]) for x in result), 5)
        self.assertTrue(any("666" in x["text"] for x in result))


if __name__ == "__main__":
    unittest.main()

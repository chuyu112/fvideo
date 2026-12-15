"""Local integration checks for importing, measuring, comparing and reusing clips."""

from __future__ import annotations
import json, threading, unittest, tempfile, subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch
import lab, comparison, live, media, precision, reason, remix, server
from smoke_live import sandbox, events


class LiveService(unittest.TestCase):
    def setUp(self):
        self.env = sandbox()
        self.call = self.env.__enter__()
        self.addCleanup(self.env.__exit__, None, None, None)

    def api(self, *a):
        return json.load(self.call(*a))

    def movie(self, colour="orange"):
        path = lab.DATA / "clip.mp4"
        subprocess.run(
            [
                media._binary("ffmpeg"),
                "-y",
                "-nostdin",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=c={colour}:size=162x288:duration=1.3:rate=12",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(path),
            ],
            check=True,
        )
        return path.read_bytes()

    def wait(self, job):
        stream = list(events(self.call, job["job"]))
        self.assertTrue(stream)
        versions = [e["version"] for e in stream]
        scores = [e["progress"] for e in stream]
        self.assertEqual(versions, sorted(versions))
        self.assertEqual(scores, sorted(scores))
        self.assertEqual(stream[-1], self.api("/api/job/" + job["job"]))
        return stream[-1]

    def test_sources_and_markers(self):
        rows = self.api("/api/cases")["cases"]
        self.assertEqual(len(rows), 97)
        self.assertEqual(len({r["template_id"] for r in rows}), 96)
        self.assertEqual({r["id"] for r in rows if r["featured"]}, {"P04", "N04"})
        self.assertFalse(self.api("/api/featured", {"id": "P04", "featured": False})["featured"])
        self.assertFalse(self.api("/api/case/P04")["featured"])
        self.assertTrue(self.api("/api/case/N04")["featured"])
        self.assertEqual(self.api("/api/case/N04")["related_id"], "P04")
        self.assertIn("问位置", self.call("/api/export/mixue").read().decode())
        for k in ("N04", "P04"):
            d = self.api("/api/case/" + k)
            cue_index = 1 if k == "P04" else 3
            points = [r[cue_index] for r in d["comparison"]["cues"]]
            self.assertEqual(points, sorted(points))
            self.assertTrue(0 <= points[0] < points[-1] < d["duration"])
            self.assertEqual(d["template_no"], 4)
            self.assertEqual(self.api("/api/remix/" + k)["skeleton"]["jadeReference"]["id"], k)

    def test_all_reference_cards(self):
        keys = set()
        for k in lab.ids():
            d = remix.reference(k)
            sk = d["skeleton"]
            self.assertRegex(sk["id"], r"^S9[0-9]+$")
            keys.add(sk["id"])
            self.assertEqual(sk["roleMode"], "any")
            self.assertNotIn(str(lab.ROOT), json.dumps(d, ensure_ascii=False))
            for part in ["hook", "pace", "conversion"]:
                self.assertTrue(sk["jadeReference"][part])
        self.assertEqual(len(keys), len(lab.ids()))

    def test_import_once_without_speech_and_gpt_failure(self):
        data = self.movie()
        import_url = "/api/live/import?name=portrait.mp4"
        remote = RuntimeError("GPT 请求未完成")
        with patch.object(reason, "invoke", side_effect=remote):
            job = self.api(import_url + "&gpt=1", data)
            self.assertEqual(self.wait(job)["status"], "error")
        k = job["id"]
        d = self.api("/api/live/" + k)
        self.assertTrue(d["in_library"] and d["frames"] and d["shots"])
        self.assertFalse(d["has_audio"])
        self.assertFalse(d["corrected"] or d["transcript"])
        self.assertTrue(self.call(d["frames"][0]["image"]).read(2) == b"\xff\xd8")
        self.assertIn("GPT", d["message"])
        choice = self.api("/api/remix/" + k)
        self.assertEqual(choice["skeleton"]["jadeReference"]["templateNo"], 97)
        job = self.api("/api/live/import?name=duplicate.mov", data)
        self.assertEqual(job["id"], k)
        self.assertEqual(self.wait(job)["status"], "done")
        self.assertEqual(len(set(x["template_id"] for x in self.api("/api/cases")["cases"])), 97)
        self.assertEqual(self.api("/api/live")["items"][0]["id"], k)
        self.assertTrue(self.api("/api/live/" + k)["windows"])
        self.assertIn("分镜", self.call("/api/live/export/" + k).read().decode())
        new = self.api(import_url, self.movie("blue"))
        self.assertEqual(self.wait(new)["status"], "done")
        self.assertEqual(lab.info(k)["template_no"], 97)
        self.assertEqual(lab.info(new["id"])["template_no"], 98)

    def test_bad_file_does_not_enter_library(self):
        job = self.api("/api/live/import?name=broken.mp4", b"broken")
        self.assertEqual(self.wait(job)["status"], "error")
        self.assertNotIn(job["id"], lab.ids())
        self.assertFalse((lab.UPLOADS / job["id"] / "source.mp4").exists())
        self.assertFalse(self.api("/api/live/" + job["id"])["in_library"])

    def test_rerun_existing_version(self):
        data = lab.source("N04").read_bytes()
        with patch.object(reason, "invoke", side_effect=AssertionError("unexpected GPT")):
            task = self.api("/api/live/import?name=copy.mp4", data)
            self.assertEqual(task["id"], "N04")
            self.assertEqual(self.wait(task)["status"], "done")
            self.assertEqual(self.api("/api/live/N04")["template_no"], 4)
            self.assertEqual(len(lab.ids()), 97)
        self.assertEqual(len(list(lab.UPLOADS.iterdir())), 0)

    def test_two_submissions_share_progress_and_recover_interrupted(self):
        started = threading.Event()
        release = threading.Event()

        def block(session, progress):
            progress(17, "样本", stage="frames")
            started.set()
            release.wait(4)
            return {}

        with patch.object(live.Session, "run", block):
            args = {"id": "P04", "gpt": False}
            a = self.api("/api/live/analyze", args)
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(a, self.api("/api/live/analyze", args))
                snap = self.api("/api/live/P04")
                self.assertEqual(snap["stage"], "frames")
                self.assertEqual(live.read_snapshot("P04", set())["status"], "error")
            finally:
                release.set()
            self.assertEqual(self.wait(a)["status"], "done")

    def test_two_slow_model_calls_leave_local_queue_available(self):
        rendezvous = threading.Barrier(3)
        release = threading.Event()

        def held(session, update, evidence, warnings):
            rendezvous.wait(5)
            release.wait(8)

        with (
            patch.object(live.Session, "sample", return_value=([], "")),
            patch.object(live.Session, "review", held),
        ):
            jobs = [self.api("/api/live/analyze", {"id": k, "gpt": True}) for k in ("P04", "N04")]
            try:
                rendezvous.wait(5)
                third = self.api("/api/live/analyze", {"id": "Z01", "gpt": False})
                self.assertEqual(self.wait(third)["status"], "done")
                for task in jobs:
                    self.assertIn(task["job"], server.active_jobs())
            finally:
                release.set()
            for task in jobs:
                self.assertEqual(self.wait(task)["status"], "done")

    def test_precise_shot_batches_and_resume(self):
        k = "P04"
        # Replace the read-only media symlink in the test directory, never the original.
        source = (lab.MEDIA / k).resolve()
        (lab.MEDIA / k).unlink()
        path = lab.MEDIA / k
        path.mkdir()
        shot = lab.read(source / "media.json")
        shot["shots"] = [dict(shot["shots"][0]) for _ in range(78)]
        (path / "01.jpg").symlink_to(source / "01.jpg")
        lab.save(path / "media.json", shot)
        record = lab.read(lab.NOTES / (k + ".json"))
        record["descriptions"] = ["已核对"] * 36 + ["未纳入 GPT 抽样，可点击查看原片。"] * 42
        lab.save(lab.NOTES / (k + ".json"), record)

        def result(i, j):
            return dict(rows=[dict(index=n, description=f"细节{n}") for n in range(i, j + 1)])

        with patch.object(reason, "invoke", side_effect=[result(37, 66), RuntimeError("quota")]):
            with self.assertRaises(RuntimeError):
                precision.finish_shots(k, lambda *_: None)
        self.assertEqual(lab.info(k)["shots"][65]["description"], "细节66")
        with patch.object(reason, "invoke", return_value=result(67, 78)) as check:
            precision.finish_shots(k, lambda *_: None)
            precision.finish_shots(k, lambda *_: None)
            self.assertEqual(check.call_count, 1)
        done = lab.info(k)["shots"]
        self.assertEqual(done[36]["description"], "细节37")
        self.assertEqual(done[-1]["description"], "细节78")

    def test_location_and_comment_evidence(self):
        import benchmarks

        d = lab.info("N04")
        raw = lab.read(lab.MEDIA / "N04" / "media.json")
        evidence = benchmarks.evaluate("N04", raw, [])
        cues = {s["name"]: s["time"] for s in evidence["signals"]}
        self.assertEqual(cues["到店线索"], 24.36)
        self.assertEqual(cues["评论引导"], 24.82)
        self.assertEqual(evidence["matches"][0]["id"], "P04")
        self.assertNotIn("N04", [r["id"] for r in evidence["matches"]])
        self.assertEqual(lab.info("P04")["template_no"], d["template_no"])

    def test_invalid_input(self):
        for endpoint, body in [
            ("/api/live/analyze", {"id": "P04", "gpt": "true"}),
            ("/api/featured", {"id": "P04", "featured": 1}),
            ("/api/live/import?name=test.exe", b"abc"),
            ("/api/live/../mapping.json", None),
            ("/api/live/export/ghost", None),
            ("/live-frame/N04/../f001.jpg", None),
            ("/api/events/" + ("a" * 24), None),
            ("/api/remix/Uabcd", None),
        ]:
            with self.subTest(path=endpoint), self.assertRaises(HTTPError):
                self.call(endpoint, body)


class EvidenceTests(unittest.TestCase):
    def test_verified_two_cuts(self):
        for k in comparison.CUTS:
            d = lab.info(k)
            result = precision.cached(k, d)
            self.assertTrue(result)
            precision.validate(result, d["duration"])
            self.assertEqual(result["beats"][-1]["end"], d["duration"])
            self.assertEqual(result["beats"][0]["start"], 0)
            with self.assertRaises(ValueError):
                result["beats"][1]["start"] += 1
                precision.validate(result, d["duration"])
        self.assertIn("蜜雪冰城", lab.info("P04")["corrected"])
        self.assertIn("蜜雪", lab.info("N04")["corrected"])
        self.assertNotIn("冰城", lab.info("N04")["corrected"])

    def test_word_checks_retain_real_times_and_never_fill_silence(self):
        import benchmarks

        short = lab.info("N04")
        checks = benchmarks.transcript_checks("N04", short)
        self.assertIn("秘血", checks[0]["heard"])
        self.assertIn("蜜雪", checks[0]["corrected"])
        self.assertGreaterEqual(checks[0]["time"], 7.0)
        self.assertLess(checks[0]["time"], 7.9)
        self.assertIn("锦蝉", checks[1]["corrected"])
        self.assertEqual(benchmarks.transcript_checks("N04", dict(short, has_audio=False)), [])
        self.assertEqual(benchmarks.transcript_checks("N04", dict(short, corrected="完全不同的口播")), [])
        for k in lab.LIB:
            d = lab.info(k)
            for item in benchmarks.transcript_checks(k, d):
                self.assertTrue(0 <= item["time"] <= item["end"] <= d["duration"])

    def test_concurrent_template_numbers(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(lab, "UPLOADS", Path(folder)):
            with ThreadPoolExecutor(5) as pool:
                results = list(pool.map(lambda i: lab.register({"id": f"U{i % 8:016x}"}), range(24)))
            self.assertEqual(sorted({v["template_no"] for v in results}), list(range(97, 105)))
            self.assertEqual(len({x["id"] for x in results}), 8)


if __name__ == "__main__":
    unittest.main()

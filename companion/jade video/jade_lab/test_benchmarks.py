"""Offline benchmark checks. No server, OCR, upload or model calls."""
import json
import re
import statistics
import unittest
from unittest.mock import patch

if __package__:
    from . import benchmarks as b
else:
    import benchmarks as b


def sample(sec, text):
    return dict(time=sec, image="f001.jpg", text=text, confidence=.8)


def clip(key):
    return b.lab.read(b.lab.MEDIA/key/"media.json")


def metric(result, name):
    return next(m for m in result["metrics"] if m["name"] == name)


class BenchmarkTests(unittest.TestCase):
    def check(self, output, duration):
        json.dumps(output, ensure_ascii=False, allow_nan=False)
        self.assertEqual(set(output), {"windows","metrics","signals","matches","warnings","tips"})
        cursor = 0.
        for item in output["windows"]:
            self.assertEqual(set(item), {"name","start","end","speech","screen","observation"})
            self.assertEqual(item["start"], cursor)
            self.assertGreater(item["end"], cursor)
            self.assertTrue(item["observation"])
            cursor = item["end"]
        self.assertEqual(cursor, duration)
        times = [s["time"] for s in output["signals"]]
        self.assertEqual(times, sorted(times))
        self.assertTrue(all(0 <= t < duration for t in times))
        self.assertEqual(len({s["id"] for s in output["matches"]}), 3)
        self.assertTrue(all(s["cover"].startswith("/frame/") and s["reason"] for s in output["matches"]))
        self.assertIn("后台数据", "".join(output["warnings"]))

    def test_corpus_and_independent_medians(self):
        raw, actual = [], None
        for k in b.lab.LIB:
            d = clip(k)
            r = b.evaluate(k, d, [])
            self.check(r, d["duration"])
            self.assertNotIn(k, {row["id"] for row in r["matches"]})
            speech = "".join(w["speech"] for w in r["windows"])
            self.assertEqual(re.sub(r"\s+", "", speech), re.sub(r"\s+", "", d["transcript"]))
            actual = [m["baseline"] for m in r["metrics"]]
            words = b.lab.read(next((b.lab.MEDIA/".speech").glob(d["sha256"]+"-"+d["language"]+"-*.json")))
            tokens = [w for s in words["segments"] for w in s["words"]]
            first = "".join(t for a,z,t in tokens if a+z < 6)
            n = len(d["shots"])
            raw.append((d["duration"], n, 10*(n-1)/d["duration"], d["shots"][0]["end"],
                        b.lab.spoken(first), b.lab.spoken(d["transcript"])/d["duration"],
                        d["duration"]-tokens[-1][1]))
        self.assertEqual(len(raw), 96)
        self.assertEqual(actual, [round(statistics.median(col), 3) for col in zip(*raw)])

    def test_same_bytes_with_new_id(self):
        d = clip("O24")
        r = b.evaluate("U999", d, [sample(1., "新加坡耳飾，這一對耳墜")])
        self.assertNotIn("O24", {m["id"] for m in r["matches"]})
        # Both earring references are relevant. The closer edit cadence can
        # outrank an exact market match, so validate the pair, not their order.
        self.assertEqual({item["id"] for item in r["matches"][:2]}, {"O25","O43"})

    def test_shift_and_split_phrase(self):
        d = {"duration": 12., "audio_offset": .5, "has_audio": True,
             "segments": [{"words":[[0.,.4,"為什麼"],[2.4,2.6,"手鐲"],[7.5,7.8,"試戴"],
                                    [9.2,9.5,"評"],[9.5,9.9,"論區"],[10.,10.4,"留言"]]}]}
        out = b.evaluate("new", d, [sample(3., "圈口"), sample(8., "價格")])
        self.check(out, 12)
        self.assertEqual([w["speech"] for w in out["windows"]], ["為什麼","手鐲","試戴","評論區留言"])
        self.assertEqual([w["screen"] for w in out["windows"]], ["","圈口","價格",""])
        observed = {s["name"]:s["time"] for s in out["signals"]}
        self.assertEqual(observed["评论引导"], 9.7)
        self.assertEqual(metric(out, "末词后余量")["value"], 1.1)
        self.assertEqual(metric(out, "前3秒口播")["value"], 3)

    def test_no_audio_ocr_only(self):
        d = {"duration": 24., "has_audio": False, "shots": [{"start":0,"end":24}]}
        out = b.evaluate("new", d, [sample(21., "留言詢價"), sample(2., "臺灣平安扣翡翠吊墜"),
                                    sample(.7, "臺灣平安扣翡翠吊墜")])
        self.check(out, 24)
        self.assertEqual(out["windows"][0]["screen"], "臺灣平安扣翡翠吊墜")
        self.assertTrue(all(not w["speech"] for w in out["windows"]))
        self.assertEqual(metric(out, "前3秒口播")["value"], 0)
        self.assertEqual(metric(out, "每10秒候选切点")["value"], 0)
        self.assertEqual([e["time"] for e in out["signals"] if e["name"]=="评论引导"], [21])
        self.assertIn("平安扣",out["matches"][0]["reason"])

    def test_early_and_missing(self):
        raw = {"duration": 20., "has_audio": True}
        out = b.evaluate("new", raw, [], complete=False)
        self.check(out, 20)
        self.assertTrue(all(m["value"] is None for m in out["metrics"][1:]))
        self.assertTrue(all("等待" in row["observation"] for row in out["windows"]))
        out = b.evaluate("new", raw, [sample(0., "怎样选择咖啡")])
        self.assertFalse(any("手镯" in tip for tip in out["tips"]))
        self.assertIn("咖啡","".join(out["tips"]))
        self.assertIn("缺少","".join(out["warnings"]))

    def test_segment_fallback(self):
        d = dict(duration=30., segments=[dict(start=0,end=28,text="评论区留言")])
        r = b.evaluate("new", d, [])
        self.assertEqual(r["signals"], [])
        self.assertIsNone(metric(r,"前3秒口播")["value"])
        self.assertIn("粗分","".join(r["warnings"]))

    def test_short_and_long(self):
        for duration in (.04, 2., 3., 7.9, 8., 8.1, 11., 300.):
            r = b.evaluate("new", dict(duration=duration,has_audio=False), [sample(0., "字幕")])
            self.check(r, duration)
        for bad in [0., -2., float("nan")]:
            with self.assertRaises(ValueError):
                b.evaluate("new", dict(duration=bad),[])

    def test_unavailable_library_does_not_guess(self):
        with patch.object(b.lab, "LIB", {}):
            out = b.evaluate("new", {"duration": 20.}, [])
            self.assertTrue(all(m["baseline"] is None for m in out["metrics"]))
            self.assertEqual(out["matches"], [])


if __name__ == "__main__":
    unittest.main()

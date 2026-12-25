"""Small local FFmpeg fixtures, no library assets or network access."""
import io
import json
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import media
import timeline


class TimelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "clip sample.mkv"

    def make(self, audio=None, vf=None, delay=0):
        cmd = [media._binary("ffmpeg"), "-nostdin", "-v", "error",
               "-f", "lavfi", "-i", "color=black:s=96x64:r=10:d=1"]
        if audio:
            cmd.extend(["-itsoffset", str(delay), "-f", "lavfi", "-i", audio, "-c:a", "pcm_s16le"])
        if vf:
            cmd.extend(["-vf", vf])
        subprocess.run([*cmd, "-c:v", "ffv1", "-vsync", "0", str(self.path)], timeout=15, check=True)
        result = timeline.measure(self.path)
        json.dumps(result, allow_nan=False)
        return result

    def test_vfr_intervals_and_audio(self):
        data = self.make("sine=frequency=400:sample_rate=44100:duration=0.3",
                         "select='eq(n,0)+eq(n,1)+eq(n,3)+eq(n,6)+eq(n,9)'")
        self.assertEqual(data["times"], [0.0, 0.1, 0.3, 0.6, 0.9])
        self.assertEqual(data["diff"], [0.0] * 5)
        self.assertEqual(data["rms"], [-21.1, -21.1, None, None, None])
        self.assertEqual(data["peak"], [-18.1, -18.1, None, None, None])
        self.assertEqual(data["audio"]["rate"], 44100)
        self.assertEqual(data["warning"], "")

    def test_no_track(self):
        data = self.make(vf="negate=enable='gte(n,5)'")
        self.assertEqual(data["times"], [i / 10 for i in range(10)])
        self.assertGreater(data["diff"][5], 220)
        self.assertEqual(data["diff"][4], 0)
        self.assertIsNone(data["audio"])
        self.assertEqual(data["rms"], [None] * 10)
        self.assertEqual(data["peak"], [None] * 10)

    def test_audio_starts_late(self):
        data = self.make("sine=frequency=440:sample_rate=48000:duration=0.4", delay=0.2)
        self.assertEqual(data["rms"], [None] * 2 + [-21.1] * 4 + [None] * 4)

    def test_partial_result_when_audio_fails(self):
        with patch.object(timeline, "_audio", side_effect=RuntimeError("decode timeout")):
            data = self.make("anullsrc=r=44100:cl=stereo:d=1")
        self.assertEqual(len(data["times"]), 10)
        self.assertIsNone(data["audio"])
        self.assertIn("测量失败", data["warning"])

    def test_silent_track(self):
        data = self.make("anullsrc=r=44100:cl=stereo:d=1")
        self.assertEqual(data["rms"], [None] * 10)
        self.assertEqual(data["peak"], [None] * 10)
        self.assertEqual(data["audio"], dict(codec="pcm_s16le", rate=44100, channels=2,
                                             lufs=None, lra=None, true_peak=None))

    def test_stereo_energy_not_phase_cancelled(self):
        data = dict(times=[0, .1, .3], rms=[None] * 3, peak=[None] * 3)
        samples = io.BytesIO(struct.pack("<8f", 1, -1, .5, -.5, 0, 0, 0, 0))
        timeline._levels(samples, 10, 2, data, .4)
        self.assertEqual(data["rms"], [0.0, -9.0, None])
        self.assertEqual(data["peak"], [0.0, -6.0, None])

    def test_duration_limit_before_decode(self):
        self.path.touch()
        with patch.object(timeline, "_probe", return_value={
            "streams": [{"codec_type": "video", "duration": "300.001"}]
        }), patch.object(timeline, "_frames") as decode:
            with self.assertRaisesRegex(ValueError, "300"):
                timeline.measure(self.path)
            decode.assert_not_called()

    def test_skip_is_from_packet(self):
        with patch.object(timeline, "_probe", return_value={
            "packets": [{"side_data_list": [{"skip_samples": 5058}]}]
        }):
            self.assertEqual(timeline._priming(self.path, {"codec_name": "aac"}, "mov,mp4"), 5058)
            self.assertEqual(timeline._priming(self.path, {"codec_name": "aac"}, "matroska"), 0)


if __name__ == "__main__":
    unittest.main()

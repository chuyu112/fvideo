"""Exercise the HTTP/UI contract in an isolated catalogue without a live account."""
from __future__ import annotations

import json
import subprocess
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import lab, live, media, reason, wechat_download as wx
from smoke_live import sandbox, events

URL = "https://weixin.qq.com/sph/TestClip"
ROUTE = "/api/live/wechat"


class WechatLive(unittest.TestCase):
    def setUp(self):
        env = sandbox()
        self.call = env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)

    def api(self, *args):
        return json.load(self.call(*args))

    def bad(self, *args):
        with self.assertRaises(HTTPError) as exc:
            self.api(*args)
        self.assertEqual(400, exc.exception.code)
        return json.load(exc.exception)

    def test_requests_and_login_are_separate(self):
        with patch.object(wx, "login") as login, patch.object(wx, "_run") as cli:
            self.bad(ROUTE, {"url": URL, "gpt": 1})
            self.bad(ROUTE, {"url": 42})
            self.bad(ROUTE, [])
            self.bad(ROUTE, b"bad")
            self.assertEqual("invalid_url", self.bad(ROUTE, {"url": "https://example.org/"})["code"])
            cli.assert_not_called()
            cli.side_effect = wx.DownloadError("login_required", "请先登录")
            self.assertEqual("login_required", self.bad(ROUTE, {"url": URL})["code"])
            self.bad(ROUTE + "/login", {"url": URL})
            login.assert_not_called()
            self.assertEqual({"ok": True}, self.api(ROUTE + "/login", {}))
            login.assert_called_once_with()
            self.assertEqual(1, cli.call_count)

    def test_link_upload_dedup_notes_and_timeline_cache(self):
        video = lab.DATA / "short.mp4"
        subprocess.run([media._binary("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=red:size=162x288:duration=1:rate=12", "-c:v", "libx264", str(video)],
                       check=True, timeout=12)
        clip = wx.Download(video, "测评样片", "作者甲", URL, False)
        with patch.object(wx, "download", return_value=clip), patch.object(reason, "invoke") as gpt:
            task = self.api(ROUTE, {"url": URL})
            k = task["id"]
            self.assertEqual("测评样片", task["title"])
            self.assertFalse(task["cached"])
            self.assertEqual("done", list(events(self.call, task["job"]))[-1]["status"])
            self.assertEqual(URL, lab.base(k)["source_url"])
            self.assertEqual("作者甲", lab.base(k)["author"])
            self.assertFalse(self.api("/api/live/" + k)["deep"])
            self.assertEqual(lab.source(k).read_bytes(), video.read_bytes())
            dup = self.api("/api/live/import?name=other.mp4", video.read_bytes())
            self.assertEqual(dup["id"], k)
            self.assertEqual("done", list(events(self.call, dup["job"]))[-1]["status"])
            self.assertEqual(1, len(list(lab.UPLOADS.glob("U*/meta.json"))))
            gpt.assert_not_called()

        note = dict(summary="实测", beats=[dict(start=0.5, name="抬手", text="跳转")],
                    sha256="wrong", transcript="逐句复听")
        path = live.folder(k) / "notes.json"
        lab.save(path, note)
        self.assertNotIn("notes", self.api("/api/live/" + k))
        lab.save(path, dict(note, sha256=media._digest(video)))
        self.assertEqual("逐句复听", self.api("/api/live/" + k)["corrected"])
        self.assertIn("抬手", self.call("/api/live/export/" + k).read().decode())
        with patch("timeline.measure", return_value={"times": [0]}) as measure:
            for _ in range(2):
                self.assertEqual([0], self.api("/api/live/timeline/" + k)["times"])
            measure.assert_called_once_with(lab.source(k))
            with self.assertRaises(HTTPError):
                self.api("/api/live/timeline/other")

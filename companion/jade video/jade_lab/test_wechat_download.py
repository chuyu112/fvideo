"""Offline wx-downloader boundary checks. No real accounts, networks, or library required."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import wechat_download as wx

URL = "https://weixin.qq.com/sph/Ab-21_C"
KEY = hashlib.sha256(URL.encode()).hexdigest()[:12]
CLIP = b"\0\0\0\x18ftypisom"
LIMIT = 1024 * 128


class DownloaderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cache = self.root / "my videos"
        self.receipt = self.cache / f".wx-{KEY}.json"
        self.exe = self.root / "wx-downloader"
        command = patch.object(wx, "_tool", return_value=str(self.exe))
        self.tool = command.start()
        self.addCleanup(command.stop)

    def fake_cli(self, body):
        self.exe.write_text(
            f"#!{Path(sys.executable).resolve()}\nimport json, sys, time\nfrom pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "if args[0] == 'download':\n"
            "    dest = Path(args[args.index('--output') + 1])\n"
            "    clip = dest / 'clip.mp4'\n"
            "    row = dict(status='downloaded', source_url=args[1], path=str(clip), bytes=12, "
            "description='片名 #标签', author='作者')\n"
            + body + "\n",
            encoding="utf-8",
        )
        self.exe.chmod(0o700)

    def fetch(self, url=URL, limit=LIMIT):
        return wx.download(url, self.cache, limit)

    def fails(self, code, func, *args):
        with self.assertRaises(wx.DownloadError) as raised:
            func(*args)
        self.assertEqual(raised.exception.code, code)
        self.assertNotIn("private-token", str(raised.exception))
        self.assertNotIn(str(self.root), str(raised.exception))

    def test_only_one_canonical_share_url_is_passed(self):
        self.fake_cli(f"""
assert args == ['download', {URL!r}, '--output', str(dest), '--cache-dir', str(dest),
                '--quality', 'h264', '--no-login', '--json']
clip.write_bytes({CLIP!r})
print(json.dumps(dict(results=[row])))
""")
        data = self.fetch(" " + URL + "/?a=1#stamp ")
        self.assertEqual(data, wx.Download(self.cache / "clip.mp4", "片名", "作者", URL, False))
        self.assertEqual(data.path.read_bytes(), CLIP)
        self.assertEqual(json.loads(self.receipt.read_bytes())["path"], str(data.path))
        again = self.fetch(URL + "?b=2")
        self.assertTrue(again.cached)
        self.assertEqual(again.path, data.path)
        self.tool.assert_called_once()
        data.path.unlink()
        self.assertFalse(self.fetch().cached)
        self.assertEqual(self.tool.call_count, 2)

    def test_invalid_link_never_runs_cli(self):
        for bad in [
            None, 0, [], "clip.mp4", "--input=other", "file:///tmp/video", URL.replace("https:", "http:"),
            URL.replace(".com/", ".com.evil/"), URL.replace(".com/", ".com:443/"),
            URL.replace("weixin", "user@weixin"), URL + "/bar", URL + "%0a", URL + ";&x",
            URL + "\n" + URL, URL + "?ref=" + URL, URL + "/../../x", URL + "#\tbad",
        ]:
            with self.subTest(value=bad):
                self.fails("invalid_url", self.fetch, bad)
        self.tool.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_existing_receipt_without_cli_and_nonlocal_paths(self):
        self.cache.mkdir()
        clip = self.cache / "video.mp4"
        clip.write_bytes(CLIP)
        record = dict(source_url=URL, path="/old/cache/video.mp4", filename=clip.name, bytes=len(CLIP))
        self.receipt.write_text(json.dumps(record))
        self.assertEqual(self.fetch().path, clip)
        self.fails("too_large", self.fetch, URL, 5)
        for change in [
            dict(filename="../private.mp4"), dict(source_url=URL + "a"), dict(bytes=0), dict(status="failed"),
        ]:
            self.receipt.write_text(json.dumps({**record, **change}))
            self.fails("invalid_result", self.fetch)
        self.receipt.write_text(json.dumps(record))
        clip.rename(self.root / "outside.mp4")
        clip.symlink_to(self.root / "outside.mp4")
        self.fails("invalid_result", self.fetch)
        self.receipt.unlink()
        self.receipt.symlink_to(self.root / "outside.mp4")
        self.fails("invalid_result", self.fetch)
        self.tool.assert_not_called()

    def test_bad_results_never_publish(self):
        outside = self.root / "outside.mp4"
        outside.write_bytes(CLIP)
        for payload in [
            "print('private-token'); sys.exit(0)",
            "rows = []",
            "rows = [row, row]",
            "row['status']='failed'",
            "row['bytes']=13",
            "row['source_url']+='a'",
            "row['filename']='../outside.mp4'",
            f"row['path']={str(outside)!r}",
            f"clip.unlink(); clip.symlink_to({str(outside)!r})",
            "clip.write_bytes(b'012345678901')",
            "clip.write_bytes(b''); row['bytes']=0",
        ]:
            with self.subTest(payload=payload):
                self.fake_cli(
                    f"clip.write_bytes({CLIP!r})\nrows = [row]\n{payload}\nprint(json.dumps(dict(results=rows)))"
                )
                self.fails("invalid_result", self.fetch)
                self.assertFalse(list(self.cache.iterdir()))
                self.assertEqual(outside.read_bytes(), CLIP)

    def test_size_limit_applies_while_writing(self):
        for limit in (0, -1, None, True):
            self.fails("invalid_limit", self.fetch, URL, limit)
        self.tool.assert_not_called()
        self.fake_cli("(dest/'unfinished.part').write_bytes(b'x'*300000)")
        self.fails("too_large", self.fetch)
        self.assertFalse(list(self.cache.iterdir()))

    def test_missing_tool_and_nonzero_exit_with_success_record(self):
        self.fails("missing_tool", wx.login)
        self.fake_cli(f"clip.write_bytes({CLIP!r})\nprint(json.dumps(dict(results=[row])))\nsys.exit(1)")
        self.fails("download_failed", self.fetch)
        self.assertFalse(list(self.cache.iterdir()))

    def test_timeout_cleanup_and_explicit_login(self):
        self.fake_cli("time.sleep(15)")
        with patch.object(wx, "_DOWNLOAD_TIMEOUT", 0.1):
            self.fails("timeout", self.fetch)
        self.assertFalse(list(self.cache.iterdir()))
        self.fake_cli("assert args == ['login', '--timeout', '300']")
        self.assertIsNone(wx.login())
        self.fake_cli("print('private-token', file=sys.stderr); sys.exit(1)")
        self.fails("login_failed", wx.login)

    def test_login_needed_is_safe_and_never_auto_opens_browser(self):
        self.fake_cli("""
assert args[0] == 'download' and '--no-login' in args
print('没有可用的元宝登录凭据，请先运行 wx-downloader login private-token', file=sys.stderr)
sys.exit(1)
""")
        self.fails("login_required", self.fetch)
        self.tool.assert_called_once()
        self.fake_cli("print(json.dumps({'results':[{'error':'请重新登录 private-token'}]})); sys.exit(1)")
        self.fails("login_required", self.fetch)
        self.fake_cli(f"print('private-token', {str(self.root)!r}, file=sys.stderr); sys.exit(1)")
        self.fails("download_failed", self.fetch)

    def test_no_overwrite_or_concurrent_cli(self):
        with wx._exclusive():
            self.fails("busy", self.fetch)
            self.fails("busy", wx.login)
        self.tool.assert_not_called()
        self.cache.mkdir()
        clip = self.cache / "clip.mp4"
        clip.write_bytes(b"keep me")
        self.fake_cli(f"clip.write_bytes({CLIP!r})\nprint(json.dumps(dict(results=[row])))")
        self.fails("storage_error", self.fetch)
        self.assertEqual(clip.read_bytes(), b"keep me")
        self.assertFalse(self.receipt.exists())


if __name__ == "__main__":
    unittest.main()

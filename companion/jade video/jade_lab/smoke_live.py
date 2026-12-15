"""Exercise a genuine new import and resumable progress in an isolated, throw-away library."""

import contextlib, json, sys, shutil, tempfile, threading, time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote
from urllib.request import Request, urlopen
import server, lab, media, reason, reports


@contextlib.contextmanager
def sandbox(cold=False):
    with tempfile.TemporaryDirectory(prefix="jade-live-test-") as name, contextlib.ExitStack() as stack:
        root = Path(name)
        measured = root / "media"
        notes = root / "reviews"
        imported = root / "imports"
        for dest in [measured, notes, imported]:
            dest.mkdir()
        for k in list(lab.LIB) + list(lab.variants()):
            (measured / k).symlink_to(lab.MEDIA / k)
            review = lab.NOTES / (k + ".json")
            if review.exists():
                shutil.copy(review, notes)
        shutil.copytree(lab.MEDIA / ".speech", measured / ".speech")
        if cold:
            target = media._digest(next(lab.ROOT.glob("张圆圆台湾1/*-123e7ba631d3.mp4")))
            for p in (measured / ".speech").glob(target + "-*.json"):
                p.unlink()
        for module in (server, lab, reason, reports):
            for key, val in [("DATA", root), ("MEDIA", measured), ("NOTES", notes), ("UPLOADS", imported)]:
                if hasattr(module, key):
                    stack.enter_context(patch.object(module, key, val))
        stack.enter_context(patch.object(media, "DATA", measured))
        with server.LocalServer(("127.0.0.1", 0), server.LabHandler) as app:
            threading.Thread(target=app.serve_forever, daemon=True).start()
            url = server.address(app.server_port)

            def call(path, obj=None):
                binary = isinstance(obj, bytes)
                payload = obj if obj is None or binary else json.dumps(obj).encode()
                req = Request(
                    url + path,
                    data=payload,
                    headers={
                        "Origin": url,
                        "Content-Type": "application/octet-stream" if binary else "application/json",
                    },
                )
                return urlopen(req, timeout=30)

            try:
                yield call
            finally:
                app.shutdown()


def events(call, job):
    with call("/api/events/" + job) as stream:
        for line in stream:
            if line.startswith(b"data: "):
                yield json.loads(line[6:])


def smoke(deep):
    path = next(lab.ROOT.glob("张圆圆台湾1/*-123e7ba631d3.mp4"))
    start = time.monotonic()
    with sandbox(cold="--cold-asr" in sys.argv) as call:
        get = lambda *args: json.load(call(*args))
        initial = get("/api/cases")["cases"]
        assert len(set(i["template_id"] for i in initial)) == 96
        q = "/api/live/import?name=" + quote(path.name) + "&gpt=" + str(int(deep))
        result = get(q, path.read_bytes())
        k = result["id"]
        print("new", k, flush=True)
        seq = []
        for job in events(call, result["job"]):
            s = get("/api/live/" + k)
            assert s["version"] >= job["version"]
            if s["cover"]:
                assert call(s["cover"]).read(2) == b"\xff\xd8"
            if s["shots"]:
                assert call(s["shots"][0]["image"]).read(2) == b"\xff\xd8"
            if (job["stage"], job["message"]) not in seq:
                print(
                    round(time.monotonic() - start, 2),
                    job["progress"],
                    job["message"],
                    len(s["frames"]),
                    flush=True,
                )
            seq.append((job["stage"], job["message"]))
        assert job["status"] == "done" and s["status"] == "done"
        assert (
            s["template_no"] == 97
            and s["in_library"]
            and s["frames"]
            and s["ocr"]
            and s["transcript"]
            and s["shots"]
        )
        assert s["metrics"] and s["matches"] and s["windows"] and s["tips"]
        if deep:
            assert s["diagnosis"]["beats"] and s["analysis"] and "拾花集" in s["draft"]["copy"]
            print(s["diagnosis"]["beats"][0], s["draft"]["copy"], flush=True)
        assert get("/api/case/" + k)["template_no"] == 97
        assert "对照" in call("/api/live/export/" + k).read().decode()
        assert get("/api/live")["items"][0]["id"] == k
        once = get("/api/live/import?name=repeat.mp4", path.read_bytes())
        assert once["id"] == k and list(events(call, once["job"]))[-1]["status"] == "done"
        after = get("/api/cases")["cases"]
        assert len(after) == len(initial) + 1 and len(set(i["template_id"] for i in after)) == 97
        if deep:
            assert get("/api/live/" + k)["diagnosis"] and get("/api/case/" + k)["analysis"]
        print("PASS", k, len(s["frames"]), len(s["shots"]), len(seq), "events", flush=True)


if __name__ == "__main__":
    smoke("--gpt" in sys.argv)

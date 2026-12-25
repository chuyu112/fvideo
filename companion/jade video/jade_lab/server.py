"""Local FVideo video lab. Only files in the matched catalogue or validated uploads are served."""

from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import json, re, secrets, mimetypes, os, threading, hashlib, tempfile, traceback
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, quote
from lab import experiment, HERE, MEDIA, UPLOADS, LIB, NOTES, info, base, ids, source, read
import media, reason, reports, lab, live, remix, comparison, wechat_download

HOST = "127.0.0.1"
PORT = 18796
JOBS = {}
GUARD = threading.Condition()
IMPORT_MUTEX = threading.Lock()
WORK = ThreadPoolExecutor(max_workers=2, thread_name_prefix="jade-local")
MODELS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="jade-gpt")
LOCKED = set()
LIMIT = 500 * 1024 * 1024
EXTS = {".mov", ".m4v", ".mp4", ".webm"}
WEB = HERE / "web"


def launch(k, kind, fn, session=None):
    with GUARD:
        token = (kind, k)
        if token in LOCKED:
            for stamp, item in JOBS.items():
                if session and item.get("live") and item["id"] == k and item["status"] == "running":
                    if session.deep and not item.get("deep"):
                        raise ValueError("本地拆解进行中，完成后可继续 GPT 深度复核。")
                    return dict(job=stamp, id=k)
            raise ValueError("本条任务正在进行，请等待完成。")
        if len(LOCKED) >= 15:
            raise ValueError("本机待处理任务较多，稍后重试。")
        stamp = secrets.token_hex(12)
        for j in list(JOBS)[:-60]:
            if JOBS[j]["status"] != "running":
                del JOBS[j]
        state = dict(job=stamp, status="running", stage="queued", version=1, progress=1, message="等待本机处理")
        if session:
            state.update(id=k, live=True, deep=session.deep)
            session.publish(state)
        LOCKED.add(token)
        JOBS[stamp] = state

    def update(percent, label, patch=None, frame_update=False, **extra):
        with GUARD:
            item = JOBS[stamp]
            if frame_update:
                n = len(patch["frames"])
                r = len(patch["ocr"])
                msg = f"已取 {n} 帧，识别到 {r} 行文字"
                if item["stage"] == "transcript":
                    msg += "，正在核对语音"
                label = msg
            item.update(
                progress=max(item["progress"], percent), message=label, version=item["version"] + 1, **extra
            )
            if session:
                session.publish(item, patch)
            if item["status"] != "running":
                LOCKED.discard(token)
            GUARD.notify_all()

    def run(step=fn):
        try:
            result = step(update)
            if session and callable(result):
                MODELS.submit(run, result)
                return
            update(
                100,
                "创作稿已保存" if kind == "create" else "已完成拆解",
                status="done",
                stage="done",
                id=k,
                **(result or {}),
            )
        except Exception as exc:
            if isinstance(exc, (ValueError, RuntimeError, KeyError, FileNotFoundError)):
                msg = str(exc)[:320]
            else:
                traceback.print_exc()
                msg = "分析出现错误，请检查本机工具或重试。"
            try:
                update(0, msg, status="error", stage="error")
            except OSError:
                with GUARD:
                    LOCKED.discard(token)
                    JOBS[stamp].update(status="error", stage="error", message="无法保存，请检查可用磁盘空间。")
                    GUARD.notify_all()

    (WORK if session else MODELS).submit(run)
    return dict(job=stamp, id=k)


def start_live(k, deep, meta=None):
    session = live.Session(k, deep, meta)
    return launch(k, "analysis", session.run, session)


def active_jobs():
    with GUARD:
        return {j for j, item in JOBS.items() if item["status"] == "running"}


def deepen(k, progress):
    progress(64, "本地分镜和口播已就绪，准备 GPT 分析", id=k)
    try:
        reason.review([k], progress)
    except ValueError:
        progress(95, "分镜内容未通过校验，正在重新核对")
        reason.review([k], progress)


def process_upload(k, meta, deep, progress):
    folder = UPLOADS / k
    path = folder / meta["path"]

    def stage(p, label):
        percent = round(p * (0.62 if deep else 0.98))
        if p >= 52:
            if not (folder / "meta.json").exists():
                lab.register(meta)
            progress(percent, label, id=k)
        else:
            progress(percent, label)

    try:
        if (
            not (MEDIA / k / "media.json").is_file()
            or read(MEDIA / k / "media.json")["transcript_source"] == "语音识别未完成"
        ):
            media.analyze(path, k, stage)
        else:
            stage(100, "已读取相同文件的本地分析")
        lab.register(meta)
    except Exception:
        if not (folder / "meta.json").exists():
            path.unlink(missing_ok=True)
        raise
    if deep:
        if not (NOTES / (k + ".json")).is_file():
            deepen(k, progress)
        else:
            progress(99, "已找到此视频的完整拆解", id=k)


def address(port):
    return f"http://{HOST}:{port}"


class LabHandler(BaseHTTPRequestHandler):
    server_version = "FVideoLab/1"

    def log_message(self, *args):
        pass

    def headers_for(self, status, size, kind, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; connect-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'",
        )
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()

    def send(self, obj, status=200, kind="application/json; charset=utf-8", extra=None):
        data = obj if isinstance(obj, bytes) else json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
        self.headers_for(status, len(data), kind, extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def file(self, p, video=False):
        total = p.stat().st_size
        kind = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix.lower() == ".m4v":
            kind = "video/mp4"
        start, end = 0, total - 1
        status = 200
        extra = {}
        if video:
            extra["Accept-Ranges"] = "bytes"
            if self.headers.get("Range"):
                m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers["Range"].strip())
                if m and any(m.groups()):
                    a, b = m.groups()
                    if a:
                        start = int(a)
                        if b:
                            end = min(total - 1, int(b))
                    else:
                        start = max(0, total - int(b))
                else:
                    start = total
                if start > end or start >= total:
                    return self.headers_for(416, 0, kind, {"Content-Range": f"bytes */{total}"})
                extra["Content-Range"] = f"bytes {start}-{end}/{total}"
                status = 206
        count = end - start + 1
        self.headers_for(status, count, kind, extra)
        if self.command == "HEAD":
            return
        with p.open("rb") as f:
            f.seek(start)
            while count:
                block = f.read(min(256 * 1024, count))
                if not block:
                    break
                self.wfile.write(block)
                count -= len(block)

    def import_file(self, query, realtime=False):
        name = Path(query.get("name", [""])[0]).name[:300]
        ext = Path(name).suffix.lower()
        if ext not in EXTS:
            raise ValueError("支持 MP4、MOV、M4V 或 WebM")
        if self.headers.get_content_type() != "application/octet-stream":
            raise ValueError("请使用文件上传入口")
        left = int(self.headers.get("Content-Length", "0"))
        deep = query.get("gpt", ["0"])[0] == "1"
        return self.send(self.ingest(self.rfile, left, name, realtime, deep))

    @staticmethod
    def ingest(stream, left, name, realtime, deep, download=None):
        # Always stage a private copy. Publishing an import must not consume the CLI cache.
        ext = Path(name).suffix.lower()
        if left <= 0 or left > LIMIT:
            raise ValueError("文件为空或超过 500 MB")
        h = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=UPLOADS, suffix=ext, delete=False) as dest:
            tmp = Path(dest.name)
            try:
                while left:
                    chunk = stream.read(min(left, 1024 * 1024))
                    if not chunk:
                        raise ValueError("文件未传完")
                    dest.write(chunk)
                    h.update(chunk)
                    left -= len(chunk)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise
        try:
            sha = h.hexdigest()
            k = "U" + sha[:16]
            with IMPORT_MUTEX:
                for idx in [*LIB, *lab.variants()]:
                    if read(MEDIA / idx / "visual.json")["sha256"] == sha:
                        if realtime:
                            return start_live(idx, deep)
                        return launch(
                            idx,
                            "analysis",
                            lambda update: deepen(idx, update) if deep and not info(idx)["analysis"] else None,
                        )
                folder = UPLOADS / k
                folder.mkdir(exist_ok=True)
                if (folder / "meta.json").exists():
                    meta = base(k)
                    if read(MEDIA / k / "visual.json")["sha256"] != sha:
                        raise ValueError("视频标识冲突，请更换文件。")
                else:
                    meta = dict(
                        id=k,
                        source="import",
                        title=Path(name).stem[:90],
                        region="未指定",
                        author="新导入",
                        hook="",
                        theme="待分析",
                        cta="",
                        copy="",
                        prompt="",
                        filename=name,
                        path="source" + ext,
                        target=None,
                        source_brand="",
                    )
                    if download:
                        meta.update(title=download.title, author=download.author or "视频号", source_url=download.source_url)
                with GUARD:
                    pending = ("analysis", k) in LOCKED
                    if not pending and not (folder / meta["path"]).exists():
                        os.replace(tmp, folder / meta["path"])
                result = (
                    start_live(k, deep, meta)
                    if realtime
                    else launch(k, "analysis", lambda update: process_upload(k, meta, deep, update))
                )
            return result
        finally:
            tmp.unlink(missing_ok=True)

    def wechat(self, params, login):
        if not isinstance(params, dict):
            raise ValueError("参数格式不正确")
        if login:
            if params:
                raise ValueError("登录请求不接受其他参数")
            wechat_download.login()
            return self.send(dict(ok=True))
        deep = params.get("gpt", False)
        if type(deep) is not bool or not isinstance(params.get("url"), str):
            raise ValueError("请填写视频号链接并选择是否使用 GPT。")
        download = wechat_download.download(params["url"], lab.DATA / "wechat", LIMIT)
        with download.path.open("rb") as stream:
            result = self.ingest(stream, os.fstat(stream.fileno()).st_size, download.path.name, True, deep, download)
        try:
            title = base(result["id"])["title"]
        except KeyError:  # The first import is registered after media inspection.
            title = download.title
        return self.send(dict(result, title=title, cached=download.cached))

    def stream(self, key):
        with GUARD:
            job = JOBS[key].copy()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if self.command == "HEAD":
            return
        while True:
            raw = json.dumps(job, ensure_ascii=False, allow_nan=False)
            self.wfile.write(("id: " + str(job["version"]) + "\ndata: " + raw + "\n\n").encode())
            self.wfile.flush()
            if job["status"] != "running":
                return
            with GUARD:
                GUARD.wait_for(lambda: key not in JOBS or JOBS[key]["version"] != job["version"], timeout=12)
                if key not in JOBS:
                    return
                job = JOBS[key].copy()

    def route(self):
        port = self.server.server_port
        if self.headers.get("Host") != f"{HOST}:{port}":
            return self.send({"error": "仅允许本机访问"}, 403)
        url = urlsplit(self.path)
        path = url.path
        if self.command == "POST":
            if self.headers.get("Origin") != address(port):
                return self.send({"error": "请在 FVideo 拆解页内操作"}, 403)
            if path in ("/api/import", "/api/live/import"):
                return self.import_file(parse_qs(url.query), path == "/api/live/import")
            res = re.fullmatch("/api/results/([a-f0-9]{24})", path)
            wechat = path in ("/api/live/wechat", "/api/live/wechat/login")
            if not res and not wechat and path not in ("/api/create", "/api/analyze", "/api/live/analyze", "/api/featured"):
                raise KeyError()
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 24000 or self.headers.get_content_type() != "application/json":
                raise ValueError("参数格式不正确")
            params = json.loads(self.rfile.read(length))
            if wechat:
                return self.wechat(params, path.endswith("/login"))
            if res:
                return self.send(experiment(res[1], params))
            if not isinstance(params, dict) or not isinstance(params.get("id"), str):
                raise ValueError("请选择参考片")
            k = params["id"]
            base(k)
            if path == "/api/featured":
                if type(params.get("featured")) is not bool:
                    raise ValueError("请指定是否标记为爆款。")
                return self.send(dict(id=k, featured=lab.featured(k, params["featured"])))
            if path == "/api/live/analyze":
                if type(params.get("gpt", False)) is not bool:
                    raise ValueError("请选择是否使用 GPT。")
                return self.send(start_live(k, params.get("gpt", False)))
            if path == "/api/create":
                return self.send(launch(k, "create", lambda update: dict(draft=reason.create(params, update))))

            def retry(progress):
                if not (MEDIA / k / "media.json").is_file() or info(k)["transcript_source"] == "语音识别未完成":
                    media.analyze(source(k), k, lambda p, m: progress(p * 0.62, m))
                deepen(k, progress)

            return self.send(launch(k, "analysis", retry))
        if path in ("/", "/index.html", "/app.js", "/app.css", "/live.js", "/live.css"):
            return self.file(WEB / (path[1:] or "index.html"))
        res = re.fullmatch("/api/results/([a-f0-9]{24})", path)
        if res:
            return self.send(experiment(res[1]))
        if path == "/api/health":
            return self.send(dict(service="jade-lab-v1", live=1, remix=1, active=len(active_jobs())))
        if path == "/api/live":
            return self.send(dict(items=live.recent(active_jobs())))
        m = re.fullmatch(r"/api/events/([a-f0-9]{24})", path)
        if m:
            return self.stream(m[1])
        m = re.fullmatch(r"/api/live/timeline/([A-Za-z0-9]+)", path)
        if m:
            return self.send(live.read_timeline(m[1]))
        m = re.fullmatch(r"/api/live/(export/)?([A-Za-z0-9]+)", path)
        if m:
            k = m[2]
            if not m[1]:
                return self.send(live.read_snapshot(k, active_jobs()))
            name = k + " 爆款实时拆解.md"
            return self.send(
                live.export(k).encode(),
                200,
                "text/markdown; charset=utf-8",
                {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name)},
            )
        m = re.fullmatch(r"/live-frame/([A-Za-z0-9]+)/(f[0-9]{3,5}\.jpg)", path)
        if m:
            return self.file(live.folder(m[1]) / "frames" / m[2])
        reference = re.fullmatch("/api/remix/([A-Za-z0-9]+)", path)
        if reference:
            return self.send(remix.reference(reference[1]))
        if path == "/api/cases":
            return self.send(dict(cases=[info(k, False) for k in ids()], gpt=bool(reason.binary())))
        if path == "/api/summary":
            return self.send(reports.summary())
        if path == "/api/drafts":
            return self.send({"drafts": reason.recent()})
        m = re.fullmatch("/api/(case|job|export)/([A-Za-z0-9_-]+)", path)
        if m:
            op, k = m.groups()
            if op == "case":
                clip = info(k)
                if clip["related_id"]:
                    clip["comparison"] = comparison.pair()
                return self.send(clip)
            if op == "job":
                with GUARD:
                    job = JOBS[k].copy()
                return self.send(job)
            if k == "mixue":
                return self.send(
                    comparison.markdown().encode(),
                    200,
                    "text/markdown; charset=utf-8",
                    {"Content-Disposition": "attachment; filename*=UTF-8''" + quote("蜜雪冰城 两版对照.md")},
                )
            name = "全库视频拆解" if k == "all" else k + " 视频拆解"
            doc = reports.export_all() if k == "all" else reports.case_md(info(k))
            return self.send(
                doc.encode(),
                200,
                "text/markdown; charset=utf-8",
                {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name + ".md")},
            )
        m = re.fullmatch("/frame/([A-Za-z0-9]+)/([0-9]{2,5}\\.jpg)", path)
        if m:
            k, image = m.groups()
            try:
                base(k)
            except KeyError:
                if not (live.folder(k) / "snapshot.json").is_file():
                    raise
            return self.file(MEDIA / k / image)
        m = re.fullmatch("/video/([A-Za-z0-9]+)", path)
        if m:
            return self.file(source(m[1]), True)
        raise KeyError()

    def handle_request(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except (KeyError, FileNotFoundError):
            self.send({"error": "未找到指定资源或任务"}, 404)
        except wechat_download.DownloadError as exc:
            self.send({"error": str(exc)[:150], "code": exc.code}, 400)
        except (ValueError, TypeError) as exc:
            self.send({"error": str(exc)[:150]}, 400)
        except Exception:
            traceback.print_exc()
            self.send({"error": "本机服务异常，请稍后重试"}, 500)

    do_GET = do_POST = do_HEAD = handle_request


class LocalServer(ThreadingHTTPServer):
    request_queue_size = 32

    def get_request(self):
        conn, peer = super().get_request()
        conn.settimeout(90)
        return conn, peer


if __name__ == "__main__":
    with LocalServer((HOST, PORT), LabHandler) as app:
        print(address(PORT), flush=True)
        app.serve_forever()

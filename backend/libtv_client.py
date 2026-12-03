"""LibTV CLI executor & read-only task progress tracker (ported from hvideo/vtrix/libtv-executor.ts)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

from media_ops import find_bin

LIBTV_MODELS: dict[str, dict[str, Any]] = {
    "seedance_2_5": {
        "id": "seedance_2_5",
        "key": "star-video2.5",
        "name": "Seedance 2.5",
        "label": "Seedance 2.5（全能参考 · 音画同步 · 推荐）",
        "resolutions": ["480p", "720p", "1080p", "4k"],
        "default_resolution": "720p",
        "min_duration": 4,
        "max_duration": 30,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
    },
    "seedance_2_5_flash": {
        "id": "seedance_2_5_flash",
        "key": "star-video2.5-flash",
        "name": "Seedance 2.5 Flash",
        "label": "Seedance 2.5 Flash（高性价比 · 快速全能参考）",
        "resolutions": ["480p", "720p"],
        "default_resolution": "720p",
        "min_duration": 4,
        "max_duration": 30,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
    },
    "seedance_2_5_draft": {
        "id": "seedance_2_5_draft",
        "key": "star-video2.5-draft",
        "name": "Seedance 2.5（样片模式）",
        "label": "Seedance 2.5 样片模式（480P 低成本试片）",
        "resolutions": ["480p"],
        "default_resolution": "480p",
        "min_duration": 4,
        "max_duration": 30,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": True,
        "prompt_limit": 15000,
    },
    "magi_2": {
        "id": "magi_2",
        "key": "magi-2",
        "name": "MAGI-2",
        "label": "MAGI-2（1080P · 稳控多角色与手拿翡翠分镜）",
        "resolutions": ["1080p"],
        "default_resolution": "1080p",
        "min_duration": 4,
        "max_duration": 30,
        "ratios": ["16:9", "9:16", "4:3", "1:1", "3:4", "21:9"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": False,
        "supports_portrait_check": False,
        "prompt_limit": 15000,
    },
    "wan_3_0": {
        "id": "wan_3_0",
        "key": "wanx3.0",
        "name": "Wan 3.0",
        "label": "Wan 3.0（长提示词 · 全能参考）",
        "resolutions": ["480P", "720P", "1080P"],
        "default_resolution": "720P",
        "min_duration": 2,
        "max_duration": 30,
        "ratios": ["adaptive", "16:9", "9:16", "4:3", "1:1", "3:4"],
        "counts": [1, 2, 4],
        "supports_audio": True,
        "supports_sound_toggle": True,
        "supports_portrait_check": False,
        "prompt_limit": 20000,
    },
}


def safe_error(text: str) -> str:
    cleaned = re.sub(r"https?://\S+", "[链接]", str(text))
    cleaned = re.sub(r"(?:Bearer|token)[ =:]+\S+", "[凭据]", cleaned, flags=re.I)
    return cleaned.strip()[-600:]


def libtv_executable() -> str:
    env_bin = os.environ.get("LIBTV_BIN")
    candidates = [env_bin] if env_bin else [str(Path.home() / ".libtv" / "libtv")]
    found = find_bin("libtv", extra_paths=[c for c in candidates if c])
    if not found:
        raise RuntimeError("未找到 LibTV CLI（~/.libtv/libtv），请先安装 LibTV CLI")
    return found


def _clean_env() -> dict[str, str]:
    allowed = {
        "HOME",
        "USERPROFILE",
        "PATH",
        "TMPDIR",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "LIBTV_CONFIG_DIR",
        "LIBTV_API_BASE_URL",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    extra_path = f"{Path.home() / '.libtv'}:{Path.home() / '.local' / 'bin'}:/opt/homebrew/bin:/usr/local/bin"
    env["PATH"] = f"{extra_path}:{env.get('PATH', '/usr/bin:/bin')}"
    return env


def run_libtv(
    args: list[str],
    cwd: str | Path,
    expect_json: bool = True,
    timeout: int = 600,
) -> Any:
    bin_path = libtv_executable()
    proc = subprocess.run(
        [bin_path, *args],
        cwd=str(cwd),
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        msg = safe_error(proc.stderr or proc.stdout)
        raise RuntimeError(msg or f"LibTV 命令退出码 {proc.returncode}")
    if not expect_json:
        return proc.stdout
    raw = proc.stdout.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Sometimes CLI prints leading log lines before JSON object
        idx = raw.find("{")
        if idx >= 0:
            try:
                return json.loads(raw[idx:])
            except json.JSONDecodeError:
                pass
        raise RuntimeError(f"LibTV 未返回有效 JSON：{safe_error(raw)}")


def check_libtv_auth(cwd: str | Path) -> dict[str, Any]:
    try:
        bin_path = libtv_executable()
    except RuntimeError as exc:
        return {"installed": False, "logged_in": False, "path": None, "detail": str(exc)}
    try:
        info = run_libtv(["account", "info"], cwd=cwd, expect_json=True, timeout=15)
        return {
            "installed": True,
            "logged_in": True,
            "path": bin_path,
            "account": info,
            "detail": "已登录 LibTV",
        }
    except Exception as exc:
        msg = str(exc)
        needs_login = "401" in msg or "未登录" in msg or "登录" in msg
        return {
            "installed": True,
            "logged_in": False,
            "path": bin_path,
            "detail": "LibTV 登录态已过期，请点击「登录 LibTV」重新授权" if needs_login else msg,
        }


def normalize_resolution(model_id: str, resolution: str) -> str:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    for r in spec["resolutions"]:
        if r.lower() == resolution.lower():
            return r
    return spec["default_resolution"]


def normalize_ratio(model_id: str, ratio: str) -> str:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    cleaned = "adaptive" if ratio.strip().lower() in ("auto", "adaptive", "自适应") else ratio.strip()
    if cleaned in spec["ratios"]:
        return cleaned
    return "9:16" if "9:16" in spec["ratios"] else spec["ratios"][0]


def build_video_node_args(
    model_id: str,
    prompt: str,
    resolution: str,
    ratio: str,
    duration: int,
    project_id: str,
    node_name: str,
    ref_node_keys: list[str],
    enable_sound: bool = True,
    count: int = 1,
    enable_portrait_check: bool = True,
) -> list[str]:
    spec = LIBTV_MODELS.get(model_id)
    if not spec:
        raise ValueError(f"不支持的 LibTV 模型：{model_id}")
    norm_res = normalize_resolution(model_id, resolution)
    norm_ratio = normalize_ratio(model_id, ratio)
    if norm_ratio not in spec["ratios"]:
        raise ValueError(f"{spec['name']} 不支持画幅 {ratio}")
    if not isinstance(duration, int) or duration < spec["min_duration"] or duration > spec["max_duration"]:
        raise ValueError(f"{spec['name']} 时长须在 {spec['min_duration']}–{spec['max_duration']} 秒之间")
    allowed_counts = spec.get("counts", [1, 2, 4])
    norm_count = count if count in allowed_counts else 1
    clean_prompt = prompt.strip()
    if not clean_prompt or len(clean_prompt) > spec["prompt_limit"]:
        raise ValueError(f"提示词为空或超过 {spec['prompt_limit']} 字符限制")
    if not ref_node_keys:
        raise ValueError("全能参考模式至少需要 1 个上传的参考节点")

    args = [
        "node",
        "create",
        node_name,
        "-p",
        project_id,
        "-t",
        "video",
        "--prompt",
        clean_prompt,
        "-s",
        f"model={spec['name']}",
        "-s",
        "modeType=mixed2video",
        "-s",
        f"resolution={norm_res}",
        "-s",
        f"ratio={norm_ratio}",
        "-s",
        f"duration={duration}",
        "-s",
        f"count={norm_count}",
    ]
    if spec.get("supports_sound_toggle", False):
        args.extend(["-s", f"enableSound={'on' if enable_sound else 'off'}"])
    if spec.get("supports_portrait_check", False):
        args.extend(["-s", f"enablePortraitCheck={1 if enable_portrait_check else 0}"])
    for node_key in ref_node_keys:
        args.extend(["--left", node_key])
    return args


def query_task_progress(task_id: str) -> dict[str, Any]:
    """Read-only task progress query (never triggers billing or re-submission)."""
    if not re.match(r"^[a-zA-Z0-9_-]{1,160}$", task_id):
        raise ValueError("LibTV 任务 ID 无效")
    config_dir = Path(os.environ.get("LIBTV_CONFIG_DIR") or (Path.home() / ".libtv"))
    cred_path = config_dir / "credentials.json"
    creds: dict[str, Any] = {}
    if cred_path.is_file():
        try:
            creds = json.loads(cred_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    token = os.environ.get("LIBTV_TOKEN", "").strip() or str(creds.get("usertoken") or "").strip()
    webid = os.environ.get("LIBTV_WEBID", "").strip() or str(creds.get("webid") or "").strip()
    if not token or not webid:
        raise RuntimeError("LibTV 登录凭据缺失，请重新登录 LibTV 后核对原任务")

    req = urllib.request.Request(
        "https://api.liblib.tv/api/task/generation/progress",
        data=json.dumps({"taskIds": [task_id]}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "token": token,
            "webid": webid,
            "x-language": "zh",
            "X-from-client": "cli",
            "X-Log-ID": str(uuid.uuid4()),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"LibTV 原任务查询 HTTP {exc.code}") from exc
    except Exception as exc:
        raise RuntimeError(f"LibTV 原任务查询失败：{safe_error(str(exc))}") from exc

    if body.get("code") != 0:
        raise RuntimeError(f"LibTV 原任务查询失败（{body.get('code')}），请检查登录状态")
    progresses = (body.get("data") or {}).get("progresses") or []
    item = next((p for p in progresses if str(p.get("taskId")) == task_id), None)
    if not item or item.get("status") not in (0, 1, 2, 3):
        raise RuntimeError("LibTV 未返回原任务的明确状态")
    status = int(item["status"])
    result_url = None
    if status == 2:
        try:
            videos = json.loads(item.get("taskResult") or "{}").get("videos") or []
            if len(videos) == 1 and isinstance(videos[0].get("previewPath"), str):
                url = videos[0]["previewPath"]
                if url.startswith("https://"):
                    result_url = url
        except Exception:
            pass
    return {
        "task_id": task_id,
        "status": status,
        "progress": max(0, min(100, int(float(item.get("progressPercent") or 0)))),
        "result_url": result_url,
    }


def download_video_file(
    result_url: str | None,
    node_id: str,
    project_id: str,
    dest_path: Path,
    work_dir: Path,
) -> Path:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".partial")
    if result_url:
        req = urllib.request.Request(result_url, method="GET")
        with urllib.request.urlopen(req, timeout=180) as resp, open(tmp_path, "wb") as out:
            shutil.copyfileobj(resp, out)
        os.replace(tmp_path, dest_path)
        return dest_path

    dl_dir = work_dir / f"dl_{node_id}"
    dl_dir.mkdir(parents=True, exist_ok=True)
    run_libtv(["download", "-n", node_id, "-p", project_id, "-o", str(dl_dir)], cwd=work_dir, expect_json=False, timeout=240)
    videos = [p for p in dl_dir.iterdir() if p.suffix.lower() in {".mp4", ".mov", ".webm"}]
    if len(videos) != 1:
        raise RuntimeError(f"LibTV 下载目录未找到唯一视频文件（找到 {len(videos)} 个）")
    shutil.copy2(videos[0], tmp_path)
    os.replace(tmp_path, dest_path)
    return dest_path


class LibtvBatchSession:
    """Shares a single LibTV canvas project and uploads the 4 locked references once."""

    def __init__(self, batch_name: str, work_dir: Path, project_id: str | None = None):
        self.batch_name = batch_name
        self.work_dir = work_dir
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.project_id = project_id
        self.uploaded_refs: dict[str, str] = {}

    def ensure_project(self) -> str:
        if self.project_id:
            return self.project_id
        res = run_libtv(["project", "create", f"FVideo · {self.batch_name}"], cwd=self.work_dir, expect_json=True, timeout=60)
        pid = (res.get("projectMeta") or {}).get("uuid")
        if not isinstance(pid, str) or not re.match(r"^[a-zA-Z0-9_-]+$", pid):
            raise RuntimeError("LibTV 项目创建未返回有效项目 ID")
        self.project_id = pid
        return pid

    def ensure_references_uploaded(
        self,
        refs: list[dict[str, str]],
        on_status: Callable[[str], None] | None = None,
    ) -> list[str]:
        """Upload 4 locked reference assets once per project and return their nodeKeys in order."""
        pid = self.ensure_project()
        keys: list[str] = []
        for idx, ref in enumerate(refs, start=1):
            slot = ref["slot"]
            if slot in self.uploaded_refs:
                keys.append(self.uploaded_refs[slot])
                continue
            label = ref["label"]
            kind = ref["kind"]  # image | audio
            file_path = ref["path"]
            if on_status:
                on_status(f"上传锁定参考素材 {idx}/{len(refs)}：{label}")
            node_name = f"参考{idx}-{label}"
            res = run_libtv(
                ["upload", node_name, "-p", pid, "-f", file_path, "-t", kind],
                cwd=self.work_dir,
                expect_json=True,
                timeout=120,
            )
            node_key = res.get("nodeKey")
            if not isinstance(node_key, str) or not node_key:
                raise RuntimeError(f"LibTV 上传「{label}」未返回节点 key")
            self.uploaded_refs[slot] = node_key
            keys.append(node_key)
        return keys

    def submit_and_wait(
        self,
        job_id: str,
        node_name: str,
        model_id: str,
        prompt: str,
        resolution: str,
        ratio: str,
        duration: int,
        ref_node_keys: list[str],
        dest_path: Path,
        existing_state: dict[str, Any] | None = None,
        on_update: Callable[[dict[str, Any]], None] | None = None,
        enable_sound: bool = True,
        count: int = 1,
        enable_portrait_check: bool = True,
    ) -> dict[str, Any]:
        """Create node, run once with submissionIntent protection, poll until done, download."""
        pid = self.ensure_project()
        state: dict[str, Any] = dict(existing_state or {})
        state["project_id"] = pid

        def notify(phase: str, detail: str, progress: int | None = None) -> None:
            state["phase"] = phase
            state["detail"] = detail
            if progress is not None:
                state["progress"] = progress
            if on_update:
                on_update(dict(state))

        # Validate arguments BEFORE creating remote node or incurring cost
        create_args = build_video_node_args(
            model_id=model_id,
            prompt=prompt,
            resolution=resolution,
            ratio=ratio,
            duration=duration,
            project_id=pid,
            node_name=node_name,
            ref_node_keys=ref_node_keys,
            enable_sound=enable_sound,
            count=count,
            enable_portrait_check=enable_portrait_check,
        )

        # If a previous attempt already submitted to LibTV, NEVER re-run — only recover!
        if state.get("submission_intent"):
            notify("recover", "正在只读核对原 LibTV 任务，绝不重复扣费")
        else:
            if not state.get("node_id"):
                notify("preparing", "正在创建 LibTV 视频节点", 10)
                created = run_libtv(create_args, cwd=self.work_dir, expect_json=True, timeout=60)
                node_id = created.get("newNodeKey")
                if not isinstance(node_id, str) or not node_id:
                    raise RuntimeError("LibTV 未创建有效视频节点")
                state["node_id"] = node_id
                state["node_name"] = node_name

            # Persist submission intent BEFORE triggering --run
            state["submission_intent"] = True
            notify("running", "已提交 LibTV，正在排队生成视频…", 18)

            # Run CLI `--run` in subprocess while polling progress every 12s
            bin_path = libtv_executable()
            proc = subprocess.Popen(
                [bin_path, "node", state["node_id"], "-p", pid, "--run"],
                cwd=str(self.work_dir),
                env=_clean_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            last_poll = 0.0
            while proc.poll() is None:
                now = time.time()
                if now - last_poll >= 12.0:
                    last_poll = now
                    try:
                        if not state.get("task_id"):
                            node_info = run_libtv(["node", state["node_id"], "-p", pid], cwd=self.work_dir, expect_json=True, timeout=20)
                            tid = ((node_info.get("data") or {}).get("taskInfo") or {}).get("taskId")
                            if tid:
                                state["task_id"] = str(tid)
                        if state.get("task_id"):
                            prog = query_task_progress(state["task_id"])
                            status_txt = "排队中" if prog["status"] == 0 else "视频生成中"
                            notify("running", f"LibTV {status_txt} · {prog['progress']}%", max(20, min(92, prog["progress"])))
                    except Exception:
                        pass
                time.sleep(1.5)

            stdout, stderr = proc.communicate()
            if proc.returncode == 0 and stdout.strip():
                try:
                    raw = stdout.strip()
                    idx = raw.find("{")
                    run_res = json.loads(raw[idx:] if idx >= 0 else raw)
                    if run_res.get("taskId"):
                        state["task_id"] = str(run_res["taskId"])
                    task_info = (run_res.get("data") or {}).get("taskInfo") or {}
                    if task_info.get("taskId"):
                        state["task_id"] = str(task_info["taskId"])
                    if run_res.get("status") == 2 or task_info.get("status") == 2:
                        notify("downloading", "视频已生成，正在下载保存…", 95)
                        out_file = download_video_file(
                            run_res.get("resultURL"),
                            state["node_id"],
                            pid,
                            dest_path,
                            self.work_dir,
                        )
                        state["output_path"] = str(out_file)
                        notify("done", "视频已保存到本地", 100)
                        return state
                except Exception:
                    pass
            elif stderr.strip():
                state["last_stderr"] = safe_error(stderr)

        # Read-only recovery/polling loop until terminal status (up to 12 minutes)
        deadline = time.time() + 720
        while time.time() < deadline:
            if not state.get("task_id") and state.get("node_id"):
                try:
                    node_info = run_libtv(["node", state["node_id"], "-p", pid], cwd=self.work_dir, expect_json=True, timeout=20)
                    tid = ((node_info.get("data") or {}).get("taskInfo") or {}).get("taskId")
                    if tid:
                        state["task_id"] = str(tid)
                except Exception:
                    pass

            if state.get("task_id"):
                prog = query_task_progress(state["task_id"])
                st = prog["status"]
                if st in (0, 1):
                    status_txt = "排队中" if st == 0 else "视频生成中"
                    notify("running", f"LibTV {status_txt} · {prog['progress']}%", max(20, min(92, prog["progress"])))
                elif st == 2:
                    notify("downloading", "视频已生成，正在下载保存…", 95)
                    out_file = download_video_file(
                        prog.get("result_url"),
                        state["node_id"],
                        pid,
                        dest_path,
                        self.work_dir,
                    )
                    state["output_path"] = str(out_file)
                    notify("done", "视频已保存到本地", 100)
                    return state
                else:
                    raise RuntimeError("LibTV 远端任务生成失败（status=3）")
            time.sleep(10)

        raise RuntimeError("等待 LibTV 生成超时（可稍后点击「恢复核对」，不会重复扣费）")

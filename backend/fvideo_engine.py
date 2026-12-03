#!/usr/bin/env python3
"""FVideo deterministic backend engine for the native macOS SwiftUI app.

Streams newline-delimited JSON (NDJSON) events to stdout so the SwiftUI app can
render live status updates across multi-region copywriting and batch video generation.
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

# Ensure local sibling imports work regardless of CWD
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from adk_production_workflow import (
    DEFAULT_LLM_MODEL,
    DEFAULT_REASONING_EFFORT,
    _draft_region_sync,
    adk_version,
    detect_prompt_ref_slots,
    list_llm_models,
    run_adk_production_async,
)
from cache_guard import MAX_RETRIES, ManifestStore, make_key, sha256_file, utc_now
from libtv_client import (
    LIBTV_MODELS,
    LibtvBatchSession,
    check_libtv_auth,
    libtv_executable,
    normalize_ratio,
    normalize_resolution,
)
from master_templates import list_master_template_summaries
from media_ops import find_bin, find_codex_bin, gate_check_video, normalize_video_loudness, prepare_reference_audio, probe_media
from region_presets import get_region_profile, list_preset_regions

APP_WORKSPACE = PROJECT_ROOT / "workspace" / "fvideo_app"
MANIFEST_PATH = APP_WORKSPACE / "manifest.json"
OUTPUTS_ROOT = APP_WORKSPACE / "outputs"
PREPARED_AUDIO_DIR = APP_WORKSPACE / "prepared_audio"

_EMIT_LOCK = threading.Lock()
_MANIFEST_LOCK = threading.Lock()


def emit(event: str, **payload: Any) -> None:
    record = {"event": event, "ts": utc_now(), **payload}
    with _EMIT_LOCK:
        sys.stdout.write(json.dumps(record, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def _enriched_env() -> dict[str, str]:
    env = dict(os.environ)
    extra = f"{Path.home() / '.local' / 'bin'}:{Path.home() / '.libtv'}:/opt/homebrew/bin:/usr/local/bin"
    env["PATH"] = f"{extra}:{env.get('PATH', '/usr/bin:/bin')}"
    return env


def _build_plan_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["items"],
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": [
                        "region",
                        "variant",
                        "title",
                        "hook",
                        "copywriting",
                        "video_prompt",
                    ],
                    "properties": {
                        "region": {"type": "string"},
                        "variant": {"type": "integer"},
                        "title": {"type": "string"},
                        "hook": {"type": "string"},
                        "copywriting": {"type": "string"},
                        "video_prompt": {"type": "string"},
                    },
                },
            }
        },
    }


def _target_char_range(duration: int) -> tuple[int, int]:
    # Follow AGENTS.md 3.5~4.8 chars/sec rule (slightly relaxed for 5s hooks)
    lo = max(14, int(round(duration * 3.3)))
    hi = max(lo + 8, int(round(duration * 4.6)))
    return lo, hi


def generate_region_scripts_with_agy(
    regions: list[str],
    variants_per_region: int,
    duration: int,
    ratio: str,
    brand_brief: str,
    model_id: str,
    llm_model: str = DEFAULT_LLM_MODEL,
    reasoning_effort: str = DEFAULT_REASONING_EFFORT,
) -> list[dict[str, Any]]:
    """Invoke local structured LLM using the unified 拾花集 2.1 SOP generator."""
    all_items: list[dict[str, Any]] = []
    for region in regions:
        profile = get_region_profile(region)
        all_items.extend(
            _draft_region_sync(
                profile=profile,
                variants=variants_per_region,
                duration=duration,
                ratio=ratio,
                brand_brief=brand_brief,
                model_id=model_id,
                revision_feedback="",
                project_root=PROJECT_ROOT,
                enriched_env=_enriched_env(),
                use_fallback=False,
                llm_model=llm_model,
                reasoning_effort=reasoning_effort,
            )
        )
    return all_items


def build_fallback_scripts(
    regions: list[str],
    variants_per_region: int,
    duration: int,
    ratio: str,
    brand_brief: str,
) -> list[dict[str, Any]]:
    """Deterministic local 拾花集 2.1 SOP fallback when offline or testing."""
    items: list[dict[str, Any]] = []
    for r in regions:
        p = get_region_profile(r)
        items.extend(
            _draft_region_sync(
                profile=p,
                variants=variants_per_region,
                duration=duration,
                ratio=ratio,
                brand_brief=brand_brief,
                model_id="seedance_2_5",
                revision_feedback="",
                project_root=PROJECT_ROOT,
                enriched_env={},
                use_fallback=True,
            )
        )
    return items


def _sanitize_filename(text: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "_", text.strip())
    return cleaned[:48] or "clip"


def _persist_batch(store: ManifestStore, batch: dict[str, Any]) -> None:
    with _MANIFEST_LOCK:
        store.save_batch(batch["id"], batch)


def execute_batch_videos(
    store: ManifestStore,
    batch: dict[str, Any],
    only_job_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Execute or resume LibTV batch video generation with cache guard and single-upload ref sharing."""
    batch_id = batch["id"]
    work_dir = APP_WORKSPACE / "runs" / batch_id
    out_dir = OUTPUTS_ROOT / batch_id
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    refs = batch["references"]
    refs_by_slot = {r["slot"]: r for r in refs}
    model_id = batch["model_id"]
    ratio = normalize_ratio(model_id, batch["ratio"])
    duration = int(batch["duration"])
    resolution = normalize_resolution(model_id, batch["resolution"])
    enable_sound = bool(batch.get("enable_sound", True))
    count = int(batch.get("count", 1))
    enable_portrait_check = bool(batch.get("enable_portrait_check", True))
    concurrency = max(1, min(4, int(batch.get("concurrency", 2))))
    normalize_audio = bool(batch.get("normalize_loudness", False))

    jobs_to_run = [
        j
        for j in batch["jobs"]
        if (only_job_ids is None or j["id"] in only_job_ids)
        and j.get("status") not in ("done",)
    ]

    if not jobs_to_run:
        batch["status"] = "done"
        _persist_batch(store, batch)
        emit("batch_done", batch=batch)
        return batch

    # Flexibly match 3-asset or 4-asset references per job prompt before checking cache
    uncached_jobs: list[dict[str, Any]] = []
    job_required_slots: dict[str, list[str]] = {}
    needed_union_slots: list[str] = []
    for job in jobs_to_run:
        slots_for_job = detect_prompt_ref_slots(job["video_prompt"])
        missing_slots = [s for s in slots_for_job if s not in refs_by_slot]
        if missing_slots:
            slot_names = {"protagonist": "花花", "storefront": "门头", "lobby": "大厅", "reference_audio": "参考音频"}
            missing_txt = "、".join(slot_names.get(s, s) for s in missing_slots)
            msg = f"该条提示词需加载 {len(slots_for_job)} 份参考素材，当前缺少：{missing_txt}"
            job["status"] = "failed"
            job["detail"] = msg
            job["error"] = msg
            emit("job_update", batch_id=batch_id, job=job)
            continue

        job_required_slots[job["id"]] = slots_for_job
        job_ref_paths = [refs_by_slot[s]["path"] for s in slots_for_job]
        cache_key = make_key(
            tool="libtv.mixed2video",
            model=model_id,
            prompt=job["video_prompt"],
            ref_files=job_ref_paths,
            extra={
                "ratio": ratio,
                "duration": duration,
                "resolution": resolution,
                "enable_sound": enable_sound,
                "count": count,
                "enable_portrait_check": enable_portrait_check,
                "ref_mode": len(slots_for_job),
            },
        )
        job["cache_key"] = cache_key
        hit = store.check_cache(cache_key)
        if hit:
            job["status"] = "done"
            job["cached"] = True
            job["progress"] = 100
            job["detail"] = f"命中本地防重缓存（{len(slots_for_job)}素材 · 未重复扣费）"
            job["output_path"] = hit["artifact"]
            job["gate_check"] = hit.get("metadata", {}).get("gate_check")
            job["error"] = None
            emit("job_update", batch_id=batch_id, job=job)
        else:
            uncached_jobs.append(job)
            for s in slots_for_job:
                if s not in needed_union_slots:
                    needed_union_slots.append(s)

    _persist_batch(store, batch)

    if not uncached_jobs:
        statuses = {j["status"] for j in batch["jobs"]}
        batch["status"] = "done" if statuses == {"done"} else ("partial" if "done" in statuses else "failed")
        _persist_batch(store, batch)
        emit("batch_done", batch=batch)
        return batch

    # Verify LibTV login before creating project or uploading references
    auth = check_libtv_auth(work_dir)
    if not auth["logged_in"]:
        msg = auth.get("detail") or "LibTV 未登录，请先点击顶部「登录 LibTV」完成授权"
        for job in uncached_jobs:
            job["status"] = "failed"
            job["detail"] = msg
            job["error"] = msg
            emit("job_update", batch_id=batch_id, job=job)
        batch["status"] = "failed"
        batch["error"] = msg
        _persist_batch(store, batch)
        emit("batch_done", batch=batch)
        return batch

    session = LibtvBatchSession(
        batch_name=batch.get("name") or batch_id,
        work_dir=work_dir,
        project_id=batch.get("libtv_project_id"),
    )
    if batch.get("libtv_uploaded_refs"):
        session.uploaded_refs.update(batch["libtv_uploaded_refs"])

    refs_to_upload = [refs_by_slot[s] for s in needed_union_slots]
    try:
        emit("status", batch_id=batch_id, message=f"正在初始化 LibTV 项目并上传本批所需 {len(refs_to_upload)} 份参考素材…")
        session.ensure_references_uploaded(
            refs_to_upload,
            on_status=lambda m: emit("status", batch_id=batch_id, message=m),
        )
        batch["libtv_project_id"] = session.project_id
        batch["libtv_uploaded_refs"] = dict(session.uploaded_refs)
        _persist_batch(store, batch)
    except Exception as exc:
        msg = f"上传参考素材到 LibTV 失败：{exc}"
        for job in uncached_jobs:
            job["status"] = "failed"
            job["detail"] = msg
            job["error"] = msg
            emit("job_update", batch_id=batch_id, job=job)
        batch["status"] = "failed"
        batch["error"] = msg
        _persist_batch(store, batch)
        emit("batch_done", batch=batch)
        return batch

    def run_single(job: dict[str, Any]) -> None:
        step_id = f"{batch_id}:{job['id']}"
        attempts = store.get_attempts(step_id)
        if attempts >= MAX_RETRIES and not (job.get("libtv") or {}).get("submission_intent"):
            job["status"] = "escalated"
            job["detail"] = f"已达最大重试次数（{MAX_RETRIES} 次），停止并上报人工"
            job["error"] = job["detail"]
            _persist_batch(store, batch)
            emit("job_update", batch_id=batch_id, job=job)
            return

        slots_for_job = job_required_slots[job["id"]]
        job_ref_node_keys = [session.uploaded_refs[s] for s in slots_for_job]
        region_slug = _sanitize_filename(f"{job['region']}_v{job['variant']}")
        dest_file = out_dir / f"{region_slug}_{model_id}_{ratio.replace(':', 'x')}_{duration}s.mp4"
        node_name = f"FVideo-{region_slug}-{job['id'][:6]}"

        job["status"] = "running"
        job["error"] = None
        job["detail"] = f"准备提交到 LibTV（按提示词自动加载 {len(job_ref_node_keys)} 份参考）…"
        job["progress"] = 5
        _persist_batch(store, batch)
        emit("job_update", batch_id=batch_id, job=job)

        def on_libtv_update(libtv_state: dict[str, Any]) -> None:
            job["libtv"] = libtv_state
            job["detail"] = libtv_state.get("detail", job["detail"])
            if libtv_state.get("progress") is not None:
                job["progress"] = int(libtv_state["progress"])
            if libtv_state.get("task_id"):
                job["task_id"] = libtv_state["task_id"]
            _persist_batch(store, batch)
            emit("job_update", batch_id=batch_id, job=job)

        try:
            final_state = session.submit_and_wait(
                job_id=job["id"],
                node_name=node_name,
                model_id=model_id,
                prompt=job["video_prompt"],
                resolution=resolution,
                ratio=ratio,
                duration=duration,
                ref_node_keys=job_ref_node_keys,
                dest_path=dest_file,
                existing_state=job.get("libtv"),
                on_update=on_libtv_update,
                enable_sound=enable_sound,
                count=count,
                enable_portrait_check=enable_portrait_check,
            )
            final_path = Path(final_state["output_path"])
            if normalize_audio:
                job["detail"] = "正在做 -14 LUFS 响度标准化…"
                emit("job_update", batch_id=batch_id, job=job)
                norm_file = final_path.with_stem(final_path.stem + "_loudnorm")
                normalize_video_loudness(final_path, norm_file)
                os.replace(norm_file, final_path)

            gate = gate_check_video(final_path)
            job["libtv"] = final_state
            job["output_path"] = str(final_path)
            job["gate_check"] = gate
            job["status"] = "done"
            job["progress"] = 100
            job["detail"] = "生成完成并已通过本地体检" if gate["passed"] else "生成完成（含体检提醒）"
            job["error"] = None
            with _MANIFEST_LOCK:
                store.record_attempt(step_id, "done", str(final_path))
                store.save_cache(
                    cache_key=job["cache_key"],
                    step=step_id,
                    tool=f"libtv.{model_id}",
                    artifact=str(final_path),
                    metadata={
                        "region": job["region"],
                        "title": job["title"],
                        "gate_check": gate,
                    },
                )
        except Exception as exc:
            err_msg = str(exc)
            with _MANIFEST_LOCK:
                rec = store.record_attempt(step_id, "failed", error=err_msg)
            job["status"] = "escalated" if rec["escalated"] else "failed"
            job["error"] = err_msg
            job["detail"] = f"失败：{err_msg}"
        finally:
            _persist_batch(store, batch)
            emit("job_update", batch_id=batch_id, job=job)

    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(run_single, j) for j in uncached_jobs]
        for fut in concurrent.futures.as_completed(futures):
            try:
                fut.result()
            except Exception as exc:
                emit("error", message=f"队列执行异常：{exc}")

    statuses = {j["status"] for j in batch["jobs"]}
    if statuses == {"done"}:
        batch["status"] = "done"
    elif "done" in statuses:
        batch["status"] = "partial"
    else:
        batch["status"] = "failed"
    _persist_batch(store, batch)
    emit("batch_done", batch=batch)
    return batch


def cmd_env_check() -> None:
    APP_WORKSPACE.mkdir(parents=True, exist_ok=True)
    codex_path = find_codex_bin()
    agy_path = find_bin("agy")
    ffmpeg_path = find_bin("ffmpeg")
    ffprobe_path = find_bin("ffprobe")
    node_path = find_bin("node")
    pi_harness_path = PROJECT_ROOT / "pi_agent" / "pi_director_harness.mjs"
    pi_pkg_installed = (PROJECT_ROOT / "pi_agent" / "node_modules" / "@earendil-works" / "pi-agent-core").is_dir()
    libtv_auth = check_libtv_auth(APP_WORKSPACE)
    emit(
        "env_check",
        ok=True,
        python_version=sys.version.split()[0],
        llm_primary="codex" if codex_path else "agy",
        default_llm_model=DEFAULT_LLM_MODEL,
        default_reasoning_effort=DEFAULT_REASONING_EFFORT,
        workspace=str(APP_WORKSPACE),
        outputs_dir=str(OUTPUTS_ROOT),
        tools={
            "adk": {"available": True, "version": adk_version()},
            "pi": {
                "available": bool(node_path and pi_pkg_installed and pi_harness_path.is_file()),
                "node_path": node_path,
                "harness_path": str(pi_harness_path),
            },
            "codex": {"available": bool(codex_path), "path": codex_path},
            "agy": {"available": bool(agy_path), "path": agy_path},
            "ffmpeg": {"available": bool(ffmpeg_path), "path": ffmpeg_path},
            "ffprobe": {"available": bool(ffprobe_path), "path": ffprobe_path},
            "libtv": libtv_auth,
        },
        llm_models=list_llm_models(),
        models=list(LIBTV_MODELS.values()),
        regions=list_preset_regions(),
        master_templates=list_master_template_summaries(),
    )


def cmd_probe_audio(audio_path: str) -> None:
    meta = probe_media(audio_path)
    dur = meta["duration_sec"]
    warning = None
    if not meta["has_audio"]:
        warning = "未检测到有效音轨"
    elif dur < 2.0:
        warning = f"时长仅 {dur:.1f}s（LibTV 要求 2–30 秒）"
    elif dur > 29.5:
        warning = f"时长 {dur:.1f}s 超过 30 秒，提交时将自动无损截取前 28 秒副本"
    emit("audio_probe", ok=True, meta=meta, warning=warning)


def cmd_libtv_login() -> None:
    bin_path = libtv_executable()
    emit("status", message="正在启动 LibTV 浏览器登录，请在打开的网页中完成授权…")
    proc = subprocess.run(
        [bin_path, "login", "web", "--open"],
        cwd=str(APP_WORKSPACE),
        env=_enriched_env(),
        capture_output=True,
        text=True,
        timeout=300,
    )
    auth = check_libtv_auth(APP_WORKSPACE)
    emit(
        "libtv_login_result",
        ok=auth["logged_in"],
        auth=auth,
        stdout=(proc.stdout or "")[-400:],
        stderr=(proc.stderr or "")[-400:],
    )


def cmd_plan_and_run(config_path: str) -> None:
    """Execute FVideo production through the Google ADK workflow pipeline."""
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    store = ManifestStore(MANIFEST_PATH)
    asyncio.run(
        run_adk_production_async(
            cfg=cfg,
            store=store,
            prepared_audio_dir=PREPARED_AUDIO_DIR,
            project_root=PROJECT_ROOT,
            enriched_env=_enriched_env(),
            execute_fn=execute_batch_videos,
            emit_fn=emit,
        )
    )


def _resolve_four_refs(raw_refs: dict[str, Any]) -> list[dict[str, str]]:
    slots = [
        ("protagonist", "主人公花花", "image"),
        ("storefront", "门头", "image"),
        ("lobby", "大厅", "image"),
        ("reference_audio", "参考音频", "audio"),
    ]
    resolved: list[dict[str, str]] = []
    for slot, label, kind in slots:
        src = str(raw_refs.get(slot) or "").strip()
        if not src or not Path(src).is_file():
            if slot == "storefront":
                continue
            raise RuntimeError(f"请先上传并锁定「{label}」参考素材")
        final_src = src
        if kind == "audio":
            audio_info = prepare_reference_audio(src, PREPARED_AUDIO_DIR)
            final_src = audio_info["path"]
        resolved.append(
            {
                "slot": slot,
                "label": label,
                "kind": kind,
                "path": final_src,
                "original_path": src,
                "sha256": sha256_file(final_src),
            }
        )
    return resolved


def cmd_run_existing(
    batch_id: str,
    job_ids: list[str] | None = None,
    edits_path: str | None = None,
    refs_path: str | None = None,
) -> None:
    store = ManifestStore(MANIFEST_PATH)
    batch = store.get_batch(batch_id)
    if not batch:
        raise RuntimeError(f"未找到批次：{batch_id}")
    if refs_path and Path(refs_path).is_file():
        raw_refs = json.loads(Path(refs_path).read_text(encoding="utf-8"))
        if isinstance(raw_refs, dict):
            batch["references"] = _resolve_four_refs(raw_refs)
    if len(batch.get("references") or []) < 3:
        raise RuntimeError("请先在左侧上传并锁定至少 3 份核心参考素材（花花、大厅、参考音频；4素材提示词另需门头）")
    if edits_path and Path(edits_path).is_file():
        edits = json.loads(Path(edits_path).read_text(encoding="utf-8"))
        for job in batch["jobs"]:
            patch = edits.get(job["id"])
            if isinstance(patch, dict):
                if "copywriting" in patch:
                    job["copywriting"] = str(patch["copywriting"])
                if "video_prompt" in patch:
                    job["video_prompt"] = str(patch["video_prompt"])
        _persist_batch(store, batch)
    only = set(job_ids) if job_ids else None
    batch["status"] = "running"
    _persist_batch(store, batch)
    execute_batch_videos(store, batch, only_job_ids=only)


def cmd_list_batches() -> None:
    store = ManifestStore(MANIFEST_PATH)
    emit("batches", ok=True, batches=store.list_batches()[:30])


def main() -> int:
    parser = argparse.ArgumentParser(description="FVideo backend engine")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("env-check")
    p_audio = sub.add_parser("probe-audio")
    p_audio.add_argument("--path", required=True)
    sub.add_parser("libtv-login")
    p_run = sub.add_parser("plan-and-run")
    p_run.add_argument("--config", required=True)
    p_resume = sub.add_parser("run-existing")
    p_resume.add_argument("--batch-id", required=True)
    p_resume.add_argument("--job-id", action="append", default=[])
    p_resume.add_argument("--edits")
    p_resume.add_argument("--refs")
    sub.add_parser("list-batches")

    args = parser.parse_args()
    try:
        if args.cmd == "env-check":
            cmd_env_check()
        elif args.cmd == "probe-audio":
            cmd_probe_audio(args.path)
        elif args.cmd == "libtv-login":
            cmd_libtv_login()
        elif args.cmd == "plan-and-run":
            cmd_plan_and_run(args.config)
        elif args.cmd == "run-existing":
            cmd_run_existing(args.batch_id, args.job_id or None, args.edits, args.refs)
        elif args.cmd == "list-batches":
            cmd_list_batches()
        return 0
    except Exception as exc:
        emit("error", ok=False, message=str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Local, process-safe cache and paid video reservations for the macOS pipeline."""

import fcntl
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def make_key(tool, model, prompt, ref_files):
    """Hash ordered file contents, independent of filenames and modification times."""
    hashes = []
    for ref in ref_files:
        digest = hashlib.sha256()
        with Path(ref).open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        hashes.append(digest.hexdigest())
    payload = json.dumps([tool, model, prompt, hashes], ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")  # noqa: UP017 - Python 3.10


def _read(root):
    path = root / "manifest.json"
    if not path.exists():
        return {"project_id": root.name, "status": "running", "budget": {"used_hero_shots": 0}}
    return json.loads(path.read_text(encoding="utf-8"))


@contextmanager
def _edit(root):
    root.mkdir(parents=True, exist_ok=True)
    # The manifest inode changes on replace. Lock a stable sidecar across the whole read/modify/write.
    with (root / ".manifest.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = _read(root)
        yield data
        with tempfile.NamedTemporaryFile(dir=root, mode="w", encoding="utf-8", delete=False) as out:
            tmp = Path(out.name)
            try:
                json.dump(data, out, indent=2, ensure_ascii=False)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
                os.replace(tmp, root / "manifest.json")
            finally:
                tmp.unlink(missing_ok=True)


def _artifact(root, path):
    if path:
        target = (root / path).resolve()
        if target.is_file() and target.stat().st_size > 0:
            return target
    return None


def _cached(root, data, key):
    return _artifact(root, data.get("cache", {}).get(key, {}).get("artifact"))


def check_cache(project_dir, step_id, cache_key):
    """Reuse exact inputs across steps. Step names are provenance, not part of the key."""
    root = Path(project_dir)
    return _cached(root, _read(root), cache_key)


def _quota(data, maximum):
    budget = data.get("budget", {})
    limit = min(maximum, budget.get("max_hero_shots", maximum))
    used = budget.get("used_hero_shots", 0)
    if used < 0 or used >= limit:
        raise RuntimeError(f"Video quota blocked ({used}/{limit})")
    return used


def check_video_quota(project_dir, max_hero_shots=3):
    _quota(_read(Path(project_dir)), max_hero_shots)


def reserve_video(project_dir, step_id, cache_key, *, approved=False, max_hero_shots=3):
    """Reserve once before submission. A lost response must be reconciled, never auto-resubmitted."""
    if approved is not True:
        raise PermissionError("Video generation requires explicit approval")
    if not cache_key or not step_id:
        raise ValueError("Missing video key or step")
    root = Path(project_dir)
    with _edit(root) as data:
        if data.get("status") == "escalated":
            raise RuntimeError("Escalated project requires review")
        reservations = data.setdefault("video_reservations", {})
        if cache_key in reservations or _cached(root, data, cache_key):
            raise RuntimeError("Video already reserved or cached")
        used = _quota(data, max_hero_shots)
        budget = data.setdefault("budget", {})
        budget.setdefault("max_hero_shots", max_hero_shots)
        budget["used_hero_shots"] = used + 1
        reservations[cache_key] = {"step": step_id, "status": "reserved", "created_at": _now()}
        data["status"] = "running"


def record_attempt(project_dir, step_id, status, artifact_path=None, error=None, *, cache_key=None, tool=None):
    """Persist a successful artifact or a failed attempt, even when escalation raises."""
    if status not in {"failed", "success"}:
        raise ValueError("Expected 'failed' or 'success'")
    root = Path(project_dir).resolve()
    escalate = False
    with _edit(root) as data:
        reservations = data.get("video_reservations", {})
        if cache_key in reservations:
            reservations[cache_key]["status"] = status
        attempts = data.setdefault("attempts", {})
        attempts[step_id] = attempts.get(step_id, 0) + 1
        if status == "success":
            path = _artifact(root, artifact_path)
            if path is None:
                raise ValueError("Successful attempt requires a nonempty file")
            if cache_key:
                data.setdefault("cache", {})[cache_key] = {
                    "step": step_id,
                    "tool": tool,
                    "artifact": str(path.relative_to(root) if path.is_relative_to(root) else path),
                    "created_at": _now(),
                }
        else:
            errors = data.setdefault("errors", [])
            errors.append({"step": step_id, "error": str(error or "failed"), "created_at": _now()})
            escalate = sum(isinstance(item, dict) and item.get("step") == step_id for item in errors) >= 2
            if escalate:
                data["status"] = "escalated"
    if escalate:
        raise RuntimeError(f"Step {step_id} failed twice, project escalated")

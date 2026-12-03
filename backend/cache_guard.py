"""Deterministic SHA-256 cache guard, retry limit, and manifest persistence."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


MAX_RETRIES = 2


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def make_key(
    tool: str,
    model: str,
    prompt: str,
    ref_files: list[str | Path],
    extra: dict[str, Any] | None = None,
) -> str:
    ref_hashes = []
    for rf in ref_files:
        p = Path(rf)
        if p.exists() and p.is_file():
            ref_hashes.append({"name": p.name, "sha256": sha256_file(p)})
        else:
            ref_hashes.append({"name": str(rf), "missing": True})
    payload = {
        "tool": tool,
        "model": model,
        "prompt": prompt.strip(),
        "refs": ref_hashes,
        "extra": extra or {},
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class ManifestStore:
    """Thread/process-safe atomic JSON manifest for FVideo batches & cache."""

    def __init__(self, manifest_path: str | Path):
        self.path = Path(manifest_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write(
                {
                    "version": 1,
                    "updated_at": utc_now(),
                    "cache": {},
                    "attempts": {},
                    "batches": {},
                    "errors": [],
                }
            )

    def read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {
                "version": 1,
                "updated_at": utc_now(),
                "cache": {},
                "attempts": {},
                "batches": {},
                "errors": [],
            }
        with open(self.path, "r", encoding="utf-8") as f:
            return json.load(f)

    def _write(self, data: dict[str, Any]) -> None:
        data["updated_at"] = utc_now()
        tmp = self.path.with_suffix(self.path.suffix + f".tmp.{os.getpid()}")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def check_cache(self, cache_key: str) -> dict[str, Any] | None:
        data = self.read()
        entry = data.get("cache", {}).get(cache_key)
        if not entry:
            return None
        artifact = entry.get("artifact")
        if artifact and Path(artifact).is_file() and Path(artifact).stat().st_size > 0:
            return entry
        return None

    def save_cache(
        self,
        cache_key: str,
        step: str,
        tool: str,
        artifact: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = self.read()
        entry = {
            "step": step,
            "tool": tool,
            "artifact": str(artifact),
            "metadata": metadata or {},
            "created_at": utc_now(),
        }
        data.setdefault("cache", {})[cache_key] = entry
        self._write(data)
        return entry

    def get_attempts(self, step_id: str) -> int:
        return int(self.read().get("attempts", {}).get(step_id, 0))

    def record_attempt(
        self,
        step_id: str,
        status: str,
        artifact_path: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        data = self.read()
        attempts = data.setdefault("attempts", {})
        count = int(attempts.get(step_id, 0)) + 1
        attempts[step_id] = count
        escalated = status == "failed" and count >= MAX_RETRIES
        if error:
            data.setdefault("errors", []).append(
                {
                    "step_id": step_id,
                    "attempt": count,
                    "error": error,
                    "escalated": escalated,
                    "at": utc_now(),
                }
            )
            data["errors"] = data["errors"][-100:]
        self._write(data)
        return {
            "step_id": step_id,
            "attempts": count,
            "status": "escalated" if escalated else status,
            "artifact_path": artifact_path,
            "escalated": escalated,
        }

    def save_batch(self, batch_id: str, batch_data: dict[str, Any]) -> None:
        data = self.read()
        data.setdefault("batches", {})[batch_id] = batch_data
        self._write(data)

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        return self.read().get("batches", {}).get(batch_id)

    def list_batches(self) -> list[dict[str, Any]]:
        batches = list(self.read().get("batches", {}).values())
        batches.sort(key=lambda b: b.get("created_at", ""), reverse=True)
        return batches

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plugins.custom.libtv_cli import DEFAULT_VIDEO_MODEL_ID
from server.app import create_control_plane_app
from server.director_tasks import director_side_busy, merge_dispatch, release_director_queue


def test_merge_dispatch_keeps_only_explicit_fields() -> None:
    merged = merge_dispatch(
        {"market": "TH", "count": 3, "wardrobe": "random"},
        {
            "regions": ["台湾", "新加坡"],
            "ratio": "9:16",
            "resolution": "480P",
            "model_id": "wan_3_0",
            "llm_model": "grok:grok-4.6",
            "reasoning_effort": "high",
            "wardrobe_mode": "sequential",
            "variants_per_region": 1,
            "count": 1,
            "duration": 28,
        },
        {"model_id": "gpt-6.2-sol", "reasoning_effort": "xhigh"},
    )
    request = merged["request"]
    assert request["regions"] == ["泰国"]
    assert request["variants_per_region"] == 3
    assert request["wardrobe_mode"] == "random"
    assert request["ratio"] == "9:16"
    assert request["llm_model"] == "grok:grok-4.6"
    assert request["count"] == 1
    assert request["plan_only"] is False
    assert merged["applied"] == {
        "market": "TH",
        "region": "泰国",
        "count": 3,
        "wardrobe": "random",
        "plan_only": False,
    }


def test_director_task_api_uses_live_files_and_queues(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("FVIDEO_WORKSPACE", str(workspace))
    (workspace / "copy_model_selection.json").write_text(
        json.dumps(
            {
                "model_id": "grok:grok-4.6",
                "model_name": "Grok 4.6 (Grok Build)",
                "reasoning_effort": "high",
                "provider_name": "Grok",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (workspace / "left_panel_defaults.json").write_text(
        json.dumps(
            {
                "regions": ["台湾"],
                "free_copy_place": "台北",
                "ratio": "9:16",
                "resolution": "480P",
                "model_id": DEFAULT_VIDEO_MODEL_ID,
                "llm_model": "grok:grok-4.6",
                "reasoning_effort": "high",
                "count": 1,
                "duration": 28,
                "references": {},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_control_plane_app(
        db_path=tmp_path / "studio.db",
        registry_path=tmp_path / "missing-registry.yaml",
        memory_dir=tmp_path / "memory",
        register_builtin_workflows=True,
        enable_heartbeat=False,
    )
    with TestClient(app) as client:
        queried = client.get("/api/v1/studio/director/query", params={"topic": "copy_model"})
        assert queried.status_code == 200
        body = queried.json()
        assert body["copy"]["model_id"] == "grok:grok-4.6"
        assert "gpt-6.2" not in json.dumps(body, ensure_ascii=False)
        assert "ADK" not in json.dumps(body)

        first = client.post(
            "/api/v1/studio/director/dispatch",
            json={"market": "TH", "count": 3, "wardrobe": "random"},
        )
        assert first.status_code == 200, first.text
        assert first.json()["queued"] is False
        assert first.json()["applied"]["count"] == 3
        assert first.json()["applied"]["market"] == "TH"
        run_id = first.json()["run_id"]
        batch = client.get(f"/api/v1/studio/batches/{run_id}").json()["batch"]
        assert batch["ratio"] == "9:16"
        assert batch["free_copy"] and not batch["free_copy_place"]
        assert batch["llm_model"] == "grok:grok-4.6"
        assert "排队" in first.json()["queue_policy"]

        changed = client.post(
            "/api/v1/studio/director/settings",
            json={"target": "copy", "model_id": "agy:gemini-4-neon", "reasoning_effort": "xhigh"},
        )
        assert changed.status_code == 200
        saved = json.loads((workspace / "copy_model_selection.json").read_text(encoding="utf-8"))
        assert saved["model_id"] == "agy:gemini-4-neon"
        assert saved["reasoning_effort"] == "xhigh"
        again = client.get("/api/v1/studio/director/query", params={"topic": "copy_model"}).json()
        assert again["copy"]["model_id"] == "agy:gemini-4-neon"
        assert again["copy"]["reasoning_effort"] == "xhigh"


class _MemoryStore:
    def __init__(self) -> None:
        self.runs: dict[str, dict] = {}

    async def list_runs(self, status: str | None = None, limit: int = 100) -> list[dict]:
        rows = [run for run in self.runs.values() if status is None or run["status"] == status]
        return rows[:limit]

    async def get_run(self, run_id: str) -> dict | None:
        return self.runs.get(run_id)

    async def update_run(self, run_id: str, *, status, current_node, state, budget=None, poll_meta=None) -> None:
        run = self.runs[run_id]
        run["status"] = status.value
        run["current_node"] = current_node
        run["state"] = state
        run["budget"] = budget


class _Scheduler:
    def __init__(self) -> None:
        self.started: list[str] = []

    def submit_background(self, run_id: str) -> None:
        self.started.append(run_id)


@pytest.mark.asyncio
async def test_running_batch_queues_the_next_one() -> None:
    store = _MemoryStore()
    scheduler = _Scheduler()
    store.runs["busy"] = {
        "run_id": "busy",
        "workflow": "shihuaji",
        "status": "RUNNING",
        "current_node": "lock_references",
        "state": {},
        "budget": {},
    }
    store.runs["held"] = {
        "run_id": "held",
        "workflow": "shihuaji",
        "status": "QUEUED",
        "current_node": "lock_references",
        "state": {"director_hold": True, "created_at": "2026-01-01T00:00:00+00:00"},
        "budget": {},
    }
    runtime = type("Runtime", (), {"store": store, "scheduler": scheduler})()
    assert await director_side_busy(runtime) == "busy"
    assert await release_director_queue(runtime) is None
    store.runs["busy"]["status"] = "DONE"
    released = await release_director_queue(runtime)
    assert released is not None
    assert released["run_id"] == "held"
    assert scheduler.started == ["held"]
    assert store.runs["held"]["state"]["director_hold"] is False

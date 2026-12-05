"""Phase 4E tests: Flova CLI (`flova`) microkernel plugin & Studio API integration."""

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityType
from plugins.custom.flova_cli import FlovaCLIProvider, check_flova_auth, parse_flova_envelope
from server.app import create_control_plane_app
from transports.base import NonRetryableTransportError, RetryableTransportError


def _make_fake_flova_binary(path: Path, *, mode: str = "ok") -> Path:
    script = f"""#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
mode = {mode!r}

def emit(obj, code=0):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(code)

if args[:1] == ["version"]:
    emit({{"code": 0, "message": "success", "data": {{"version": "v0.0.17"}}}})

if args[:2] == ["auth", "status"]:
    emit({{
        "code": 0, "message": "success",
        "data": {{"profile": "prod", "api_base": "https://service.flova.ai/api/agent/v3", "token_stored": True}},
    }})

if args[:2] == ["account", "user"]:
    if mode == "unauth":
        emit({{
            "code": "401", "message": "Authentication is required", "request_id": "req_401",
            "data": {{"error_code": "UNAUTHORIZED"}}, "error": {{"retryable": False}},
        }}, 1)
    emit({{
        "code": 0, "message": "success",
        "data": {{"user_id": "u_flova_1", "nickname": "TestDirector", "upgrade_url": "https://www.flova.ai/pricing"}},
    }})

if args[:2] == ["project", "list"]:
    emit({{"code": 0, "message": "success", "data": {{"projects": [{{"project_id": "p_demo_1", "name": "Demo"}}]}}}})

if args[:2] == ["project", "create"]:
    emit({{
        "code": 0, "message": "success",
        "data": {{"project_id": "p_created_99", "project_url": "https://www.flova.ai/project/?id=p_created_99"}},
    }})

if args[:1] == ["upload"]:
    emit({{
        "code": 0, "message": "success",
        "data": {{"file_url": "https://cdn.example/u1.png", "file_type": "image", "api_version": "v3"}},
    }})

if args[:1] == ["run"]:
    if mode == "membership":
        emit({{
            "code": "membership_required", "message": "Membership required", "request_id": "req_mem",
            "data": {{"upgrade_url": "https://www.flova.ai/pricing"}},
            "error": {{"retryable": False, "user_action_required": "subscribe"}},
        }}, 1)
    if mode == "credits":
        emit({{
            "code": "insufficient_credits", "message": "Out of credits", "request_id": "req_cr",
            "data": {{"upgrade_url": "https://www.flova.ai/topup"}},
            "error": {{"retryable": False, "user_action_required": "buy_credits"}},
        }}, 1)
    if mode == "not_ready":
        emit({{
            "code": "run_result_not_ready", "message": "run result is not ready yet", "request_id": "req_nr",
            "data": {{
                "project_id": "p_created_99", "stream_chat_id": "s_77",
                "retry_result": "flova run result p_created_99 --stream-chat-id s_77",
            }},
            "error": {{"retryable": True}},
        }}, 1)
    emit({{
        "code": 0,
        "message": "success",
        "request_id": "req_ok",
        "data": {{
            "status": "completed",
            "project_id": "p_created_99",
            "project_url": "https://www.flova.ai/project/?id=p_created_99",
            "stream_chat_id": "s_ok_1",
            "assistant_messages": [
                {{
                    "message_id": "m_1",
                    "contents": [{{"type": "text", "text": "Generated video successfully."}}],
                    "artifacts": [
                        {{
                            "resource_id": "r_vid_1",
                            "media_type": "video",
                            "artifact_role": "video_clip",
                            "status": "success",
                            "resource_url": "https://signed.example/secret-token-vid.mp4"
                        }}
                    ]
                }}
            ]
        }}
    }})

emit({{"code": "unknown_cmd", "message": f"unsupported: {{args}}"}}, 1)
"""
    path.write_text(script, encoding="utf-8")
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def test_flova_envelope_parser_and_auth_check(tmp_path: Path) -> None:
    parsed = parse_flova_envelope('some log\n{"code":0,"message":"success","data":{"version":"v0.0.17"}}\n')
    assert parsed["code"] == 0
    assert parsed["data"]["version"] == "v0.0.17"

    ok_bin = _make_fake_flova_binary(tmp_path / "flova_ok", mode="ok")
    info_ok = check_flova_auth(str(ok_bin))
    assert info_ok["installed"] is True
    assert info_ok["logged_in"] is True
    assert info_ok["version"] == "v0.0.17"

    unauth_bin = _make_fake_flova_binary(tmp_path / "flova_unauth", mode="unauth")
    info_unauth = check_flova_auth(str(unauth_bin))
    assert info_unauth["installed"] is True
    assert info_unauth["logged_in"] is False


async def test_flova_provider_error_contract_and_e2e_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1) Non-retryable membership_required surfaces upgrade_url
    mem_bin = _make_fake_flova_binary(tmp_path / "flova_mem", mode="membership")
    prov_mem = FlovaCLIProvider(binary=str(mem_bin))
    with pytest.raises(NonRetryableTransportError) as exc_mem:
        await prov_mem.run_agent("p_1", "Make a video")
    assert "https://www.flova.ai/pricing" in str(exc_mem.value)

    # 2) Non-retryable insufficient_credits surfaces top-up link
    cr_bin = _make_fake_flova_binary(tmp_path / "flova_cr", mode="credits")
    prov_cr = FlovaCLIProvider(binary=str(cr_bin))
    with pytest.raises(NonRetryableTransportError) as exc_cr:
        await prov_cr.run_agent("p_1", "Make a video")
    assert "https://www.flova.ai/topup" in str(exc_cr.value)

    # 3) Recoverable run_result_not_ready raises RetryableTransportError with retry_result command
    nr_bin = _make_fake_flova_binary(tmp_path / "flova_nr", mode="not_ready")
    prov_nr = FlovaCLIProvider(binary=str(nr_bin))
    with pytest.raises(RetryableTransportError) as exc_nr:
        await prov_nr.run_agent("p_1", "Make a video")
    assert "flova run result p_created_99 --stream-chat-id s_77" in str(exc_nr.value)

    # 4) Full e2e video_generate: create project -> dedup upload -> run --file-from -> download + redact signed URL
    ok_bin = _make_fake_flova_binary(tmp_path / "flova_ok", mode="ok")
    prov_ok = FlovaCLIProvider(binary=str(ok_bin))

    async def _fake_download(url: str, output_path: str | Path) -> Path:
        assert "signed.example" in url
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"FAKE_MP4_DATA")
        return out

    monkeypatch.setattr(prov_ok, "download_url_to_path", _fake_download)

    ref_img = tmp_path / "ref.png"
    ref_img.write_bytes(b"\x89PNG\r\n\x1a\nREF")
    out_mp4 = tmp_path / "out" / "flova_result.mp4"

    res = await prov_ok.invoke(
        CapabilityRequest(
            capability=CapabilityType.VIDEO_GENERATE,
            run_id="run_flova_e2e",
            node_name="flova_video",
            payload={
                "action": "video_generate",
                "prompt": "Generate a 15-second jadeite showcase clip.",
                "ref_image_paths": [str(ref_img)],
                "output_path": str(out_mp4),
                "work_dir": str(tmp_path / "work"),
            },
            input_files=[str(ref_img)],
        )
    )
    assert res.status == "completed"
    assert res.provider == "flova.cli"
    assert res.data["project_id"] == "p_created_99"
    assert res.data["project_url"] == "https://www.flova.ai/project/?id=p_created_99"
    assert res.data["stream_chat_id"] == "s_ok_1"
    assert Path(str(res.data["output_path"])).read_bytes() == b"FAKE_MP4_DATA"
    # Signed URL must be redacted from durable artifact metadata
    assert "resource_url" not in res.data["artifacts"][0]


def test_studio_api_flova_bootstrap_projects_and_bg_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ok_bin = _make_fake_flova_binary(tmp_path / "flova_studio", mode="ok")
    monkeypatch.setenv("FLOVA_CLI_BIN", str(ok_bin))

    reg_copy = tmp_path / "registry.yaml"
    shutil.copy2("plugins/registry.yaml", reg_copy)
    app = create_control_plane_app(
        db_path=tmp_path / "flova_studio.db",
        registry_path=reg_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir="plugins/custom",
        enable_heartbeat=False,
    )
    with TestClient(app) as client:
        boot = client.get("/api/v1/studio/bootstrap")
        assert boot.status_code == 200
        bdata = boot.json()
        assert bdata["tools"]["flova"]["installed"] is True
        assert bdata["tools"]["flova"]["logged_in"] is True
        assert any(p["id"] == "flova.cli" for p in bdata["video_providers"])

        proj = client.get("/api/v1/studio/flova/projects")
        assert proj.status_code == 200
        assert proj.json()["projects"][0]["project_id"] == "p_demo_1"

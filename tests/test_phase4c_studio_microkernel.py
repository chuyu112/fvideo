from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from kernel.models import CapabilityRequest, CapabilityResult
from plugins.custom.libtv_cli import build_video_node_args, plan_libtv_count_chunks
from server.app import create_control_plane_app
from transports.base import BaseProvider
from transports.media_pool import resolve_media_binary
from workflows.shihuaji_assets import (
    HOOK_ARCHETYPES,
    VALUE_CODENAMES,
    build_fallback_sop_items,
    detect_prompt_ref_slots,
    estimate_copywriting_duration_sec,
    get_master_template,
    get_region_codenames,
    get_region_profile,
    is_agy_model,
    list_llm_models,
    list_master_template_summaries,
    load_master_templates,
    resolve_agy_model,
    resolve_llm_route,
    sync_prompt_duration_spec,
    validate_sop_item,
)


def _make_dummy_png(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    return path


def _make_mp3(path: Path, seconds: int) -> Path:
    ffmpeg = resolve_media_binary("ffmpeg")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "128k",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


def _make_mp4(path: Path, seconds: float = 3.0) -> Path:
    ffmpeg = resolve_media_binary("ffmpeg")
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x1E293B:s=360x640:r=24:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-af",
            "volume=-14dB",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-shortest",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


class _MockLibTvCliProvider(BaseProvider):
    def __init__(self) -> None:
        self.name = "libtv.cli"
        self.upload_calls = 0
        self.video_calls = 0
        self.recorded_ref_counts: list[int] = []
        self.recorded_durations: list[int] = []
        self.recorded_prompts: list[str] = []

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        action = str(req.payload.get("action") or "").lower()
        if action == "upload_refs":
            self.upload_calls += 1
            uploaded = {
                str(r["slot"]): f"node_{r['slot']}" for r in (req.payload.get("refs") or [])
            }
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={"project_id": "proj_mock_1", "uploaded_refs": uploaded},
            )
        self.video_calls += 1
        ref_keys = list(req.payload.get("ref_node_keys") or [])
        self.recorded_ref_counts.append(len(ref_keys))
        self.recorded_durations.append(int(req.payload.get("duration") or 0))
        self.recorded_prompts.append(str(req.payload.get("prompt") or ""))
        out_mp4 = Path(str(req.payload["output_path"]))
        _make_mp4(out_mp4, seconds=3.0)
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "output_path": str(out_mp4),
                "project_id": "proj_mock_1",
                "node_id": f"vid_{self.video_calls}",
                "task_id": f"task_{self.video_calls}",
            },
            artifact_uri=str(out_mp4),
        )


class _MockDirectorLLMProvider(BaseProvider):
    def __init__(self, name: str = "agy.claude_opus") -> None:
        self.name = name
        self.calls = 0
        self.last_model: str | None = None

    async def invoke(self, req: CapabilityRequest) -> CapabilityResult:
        self.calls += 1
        self.last_model = req.payload.get("model")
        if req.node_name == "studio.director_chat":
            return CapabilityResult(
                status="completed",
                provider=self.name,
                data={
                    "reply": f"已通过微内核路由（{self.name}）为你切换为 Z05 母版并锁定新加坡。",
                    "actions": [
                        {
                            "type": "update_settings",
                            "payload_json": '{"template_id": "Z05", "regions": ["新加坡"]}',
                        }
                    ],
                },
            )
        prompt_text = str(req.payload.get("prompt") or "")
        match = re.search(r"variant 编号：\[([0-9,\s]+)\]", prompt_text)
        target_vars = [int(x.strip()) for x in match.group(1).split(",") if x.strip()] if match else [1]
        cn_nums = ["一", "二", "三", "四", "五", "六", "七", "八", "九", "十"]
        return CapabilityResult(
            status="completed",
            provider=self.name,
            data={
                "items": [
                    {
                        "variant": v,
                        "duration": 25 if v % 2 == 0 else 21,
                        "title": f"新加坡天然翡翠源头直发 独立版#{v}",
                        "hook": f"这下新加坡懂翡翠的第{cn_nums[v % 10]}批姐妹都要羡慕啦！",
                        "copywriting": (
                            (
                                f"这下新加坡懂翡翠的姐妹都要羡慕啦！第{cn_nums[v % 10]}个必看角度来了！"
                                "我亲自逛了一圈拾花集珠宝广东源头大展厅，上万件天然真翡翠水头都超赞！"
                                "专柜买一件的预算，在这里居然能挑好几件，现场自然光实拍还有权威证书，包邮包清关直接送到家！"
                                "想看最新带价画册，底下留言加一我免费发你！拾花集珠宝，拾花集里，拾美好。"
                            )
                            if v % 2 == 0
                            else (
                                f"这下新加坡懂翡翠的姐妹都要羡慕啦！第{cn_nums[v % 10]}个角度来了！"
                                "我逛了一圈拾花集珠宝广东源头展厅，天然真翡翠水头超赞！"
                                "专柜买一件预算这里挑好几件，包邮包清关送到家！"
                                "想看新款画册底下留言加一！拾花集珠宝，拾花集里，拾美好。"
                            )
                        ),
                        "video_prompt": (
                            f"【本条视频总时长：{25 if v % 2 == 0 else 21}秒｜"
                            f"全部口播台词在{23 if v % 2 == 0 else 19}.0秒前自然说完，最后1.5至2秒闭唇微笑定格】\n"
                            "@图片1 锁定花花原貌；@图片2 锁定拾花集珠宝拱顶大展厅；"
                            f"@音频3 锁定花花干声。全程无背景音乐（no music）。版本编号{v}。镜头1（0-3.0秒）："
                            + ("精细电影级纪实分镜与光学融合描写。" * 55)
                        ),
                    }
                    for v in target_vars
                ]
            },
        )


def test_shihuaji_sop_gates_24_templates_and_ag_routing() -> None:
    summaries = list_master_template_summaries()
    assert len(summaries) == 24
    ids = {s["id"] for s in summaries}
    assert {"P01", "P12", "Z01", "Z12"}.issubset(ids)

    z05 = get_master_template("Z05")
    assert z05 is not None and z05["duration"] == 22 and z05["ref_mode"] == 3
    assert detect_prompt_ref_slots(z05["video_prompt"]) == ["protagonist", "lobby", "reference_audio"]
    assert detect_prompt_ref_slots("@图片1 花花 @图片2 门头 @图片3 大厅 @音频1") == [
        "protagonist",
        "storefront",
        "lobby",
        "reference_audio",
    ]

    # Anti-telegraphic & 翡翠 vs 和田玉 category gate
    tw = get_region_profile("台湾")
    choppy_item = {
        "hook": "台灣愛玉姊妹，專櫃先等等",
        "copywriting": (
            "台灣愛玉姊妹，專櫃先等等，廣東源頭直營，超過三百坪，天然翡翠，水頭超清亮，"
            "一件也算，產地批發價，幾千塊新台幣，就挑得到，附權威證書，留言寫翡翠，"
            "免費傳妳，最新畫冊跟報價，拾花集珠寶，拾花集裡，拾美好。"
        ),
        "video_prompt": "@图片1 花花 @图片2 大厅 @音频3 干声 no music 镜头1：" + ("精细描写" * 200),
    }
    issues = "\n".join(validate_sop_item(choppy_item, 1, tw, 21))
    assert "电报清单体" in issues
    assert "混为一谈" in issues
    assert "愛玉" in issues

    # AG 反重力 model catalog & microkernel provider routing
    llms = list_llm_models(active_router_providers={"kimi.k2"})
    ids_set = {m["id"] for m in llms}
    assert {"agy:gemini-4-neon", "agy:claude-opus-5-5", "kimi.k2"}.issubset(ids_set)
    assert is_agy_model("agy:claude-opus-5-5")
    assert resolve_agy_model("agy:gemini-4-neon", "xhigh") == "gemini-4-neon-xhigh"
    assert resolve_agy_model("agy:claude-opus-5-5", "xhigh") == "claude-opus-5-5-high"
    prov, slug, eff, label = resolve_llm_route("agy:claude-opus-5-5", "high")
    assert prov == "agy.claude_opus"
    assert slug == "claude-opus-5-5-high"
    assert eff == "high"
    assert "AG 反重力" in label

    # LibTV CLI MAGI-2 exact schema contract
    magi_args = build_video_node_args(
        model_id="magi_2",
        prompt="拾花集 2.1 SOP 分镜",
        resolution="720p",
        ratio="adaptive",
        duration=21,
        project_id="proj_1",
        node_name="FVideo-magi",
        ref_node_keys=["k1", "k2", "k3"],
        enable_sound=True,
        count=2,
        enable_portrait_check=True,
    )
    assert "model=MAGI-2" in magi_args
    assert "resolution=1080p" in magi_args
    assert "ratio=9:16" in magi_args
    assert not any(a.startswith("enableSound=") for a in magi_args)
    assert not any(a.startswith("enablePortraitCheck=") for a in magi_args)

    # 13 TTS-safe Chinese value codenames + region-aware filtering (TW gets 全聯, US gets 免税店)
    assert len(VALUE_CODENAMES) == 13
    for vc in VALUE_CODENAMES:
        assert not re.search(r"[0-9A-Za-z]", vc.simp)
        assert not re.search(r"[0-9A-Za-z]", vc.trad)
    tw_codes = {c["name"] for c in get_region_codenames(tw)}
    us_codes = {c["name"] for c in get_region_codenames(get_region_profile("美国"))}
    assert {"翡翠界蜜雪冰城", "翡翠界胖東來", "翡翠界好市多", "翡翠界全聯", "翡翠界奧特萊斯"}.issubset(tw_codes)
    assert "翡翠界免稅店" not in tw_codes
    assert {"翡翠界蜜雪冰城", "翡翠界山姆", "翡翠界好市多", "翡翠界免税店", "翡翠界迪卡侬"}.issubset(us_codes)
    assert "翡翠界全联" not in us_codes

    # 24 real master templates calibrate within ±2s under deterministic duration estimator
    for tpl in load_master_templates():
        est = estimate_copywriting_duration_sec(tpl["copywriting"], min_duration=4, max_duration=30)
        assert abs(est - int(tpl["duration"])) <= 2

    # Prompt duration header sync is explicit & idempotent
    p1 = sync_prompt_duration_spec("@图片1 花花 镜头1（0-3.0秒）", 25)
    assert p1.startswith("【本条视频总时长：25秒｜全部口播台词在23.0秒前自然说完")
    p2 = sync_prompt_duration_spec(p1, 21)
    assert p2.startswith("【本条视频总时长：21秒｜全部口播台词在19.0秒前自然说完")
    assert p2.count("【本条视频总时长：") == 1

    # 20 distinct viral hook archetypes + 1..20 fallback items all pass 2.1 SOP gates
    assert len(HOOK_ARCHETYPES) == 20
    tw_items_20 = build_fallback_sop_items(tw, 20, 30, "9:16", auto_duration=True)
    assert len(tw_items_20) == 20
    assert len({it["title"] for it in tw_items_20}) == 20
    assert len({it["hook"] for it in tw_items_20}) >= 18
    for idx, it in enumerate(tw_items_20, start=1):
        assert 16 <= int(it["duration"]) < 30  # Never forced to pad to 30s cap!
        assert f"【本条视频总时长：{it['duration']}秒" in it["video_prompt"]
        assert validate_sop_item(it, idx, tw, int(it["duration"]), auto_duration=True, max_duration=30) == []

    # LibTV chunk decomposition helper stays exact for 1..20
    for total in range(1, 21):
        chunks = plan_libtv_count_chunks(total, [1, 2, 4])
        assert sum(chunks) == total
        assert all(c in {1, 2, 4} for c in chunks)
    assert plan_libtv_count_chunks(10, [1, 2, 4]) == [4, 4, 2]
    assert plan_libtv_count_chunks(20, [1, 2, 4]) == [4, 4, 4, 4, 4]


def test_unified_microkernel_studio_api_end_to_end(tmp_path: Path) -> None:
    reg_copy = tmp_path / "registry.yaml"
    shutil.copy2("plugins/registry.yaml", reg_copy)
    app = create_control_plane_app(
        db_path=tmp_path / "studio.db",
        registry_path=reg_copy,
        memory_dir=tmp_path / "memory",
        custom_plugins_dir="plugins/custom",
        enable_heartbeat=False,
    )

    mock_libtv = _MockLibTvCliProvider()
    mock_llm = _MockDirectorLLMProvider("agy.claude_opus")

    huahua = _make_dummy_png(tmp_path / "huahua.png")
    storefront = _make_dummy_png(tmp_path / "storefront.png")
    lobby = _make_dummy_png(tmp_path / "lobby.png")
    long_audio = _make_mp3(tmp_path / "huahua_33s.mp3", seconds=33)

    with TestClient(app) as client:
        rt = app.state.runtime
        rt.router.register_provider("libtv.cli", mock_libtv)
        rt.router.register_provider("agy.claude_opus", mock_llm)
        rt.router.reload_from_yaml()

        # 1. Bootstrap reports all 4 microkernel workflows, 24 master templates, 11 regions & AG models
        boot = client.get("/api/v1/studio/bootstrap")
        assert boot.status_code == 200
        bdata = boot.json()
        assert bdata["engine"] == "self-hosted-microkernel"
        assert {"bgm", "dub", "drama", "shihuaji"}.issubset(set(bdata["workflows"]))
        assert len(bdata["master_templates"]) == 24
        assert len(bdata["regions"]) == 11

        # 2. Audio probe warns > 30s cleanly via local.ffmpeg_pool
        probe_resp = client.post("/api/v1/studio/probe-audio", json={"path": str(long_audio)})
        assert probe_resp.status_code == 200
        assert probe_resp.json()["meta"]["duration_sec"] > 30.0
        assert probe_resp.json()["warning"] is not None

        def _wait_run(rid: str, timeout: float = 20.0) -> dict[str, Any]:
            deadline = time.time() + timeout
            while time.time() < deadline:
                b = client.get(f"/api/v1/studio/batches/{rid}").json()["batch"]
                if b.get("run_status") in ("DONE", "ESCALATED", "CANCELLED"):
                    return b
                time.sleep(0.1)
            raise AssertionError(f"Run {rid} did not finish within {timeout}s")

        # 3. Direct 0-latency Taiwan master template Z05 plan (plan_only=True -> zero LLM, zero video calls!)
        plan_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(huahua),
                    "storefront": str(storefront),
                    "lobby": str(lobby),
                    "reference_audio": str(long_audio),
                },
                "regions": ["台湾"],
                "template_id": "Z05",
                "direct_load_taiwan_template": True,
                "duration": 22,
                "model_id": "magi_2",
                "resolution": "1080p",
                "plan_only": True,
            },
        )
        assert plan_resp.status_code == 200
        run_id = plan_resp.json()["run_id"]
        batch = _wait_run(run_id)
        assert mock_llm.calls == 0
        assert mock_libtv.video_calls == 0
        assert batch["status"] == "planned"
        assert len(batch["jobs"]) == 1
        assert "[Z05]" in batch["jobs"][0]["title"]

        # 4. Trigger production -> Z05 is 3-ref so LibTV receives 3 refs even though 4 are uploaded!
        prod_resp = client.post(
            f"/api/v1/studio/batches/{run_id}/produce",
            json={"edits": {}, "references": {}},
        )
        assert prod_resp.status_code == 200
        done_batch = _wait_run(run_id)
        assert done_batch["status"] == "done"
        assert done_batch["jobs"][0]["status"] == "done"
        assert Path(done_batch["jobs"][0]["output_path"]).is_file()
        assert mock_libtv.video_calls == 1
        assert mock_libtv.recorded_ref_counts == [3]

        # 5. Identical second run with same prompt + refs + params hits microkernel SHA-256 cache (0 extra video calls!)
        plan2_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(huahua),
                    "storefront": str(storefront),
                    "lobby": str(lobby),
                    "reference_audio": str(long_audio),
                },
                "regions": ["台湾"],
                "template_id": "Z05",
                "direct_load_taiwan_template": True,
                "duration": 22,
                "model_id": "magi_2",
                "resolution": "1080p",
                "plan_only": False,
            },
        )
        assert plan2_resp.status_code == 200
        done2 = _wait_run(plan2_resp.json()["run_id"])
        assert done2["status"] == "done"
        assert done2["jobs"][0]["cached"] is True
        assert mock_libtv.video_calls == 1

        # 6. Director chat powered by ContextCompiler + AG 反重力 returns structured actions & persists history
        chat_resp = client.post(
            "/api/v1/studio/chat/default",
            json={
                "message": "切到 Z05 母版给新加坡写文案",
                "llm_model": "agy:claude-opus-5-5",
                "reasoning_effort": "high",
                "workspace_context": {"selected_regions": ["台湾"]},
                "distill_memory": False,
            },
        )
        assert chat_resp.status_code == 200
        cdata = chat_resp.json()
        assert cdata["provider"] == "agy.claude_opus"
        assert len(cdata["actions"]) == 1
        assert cdata["actions"][0]["type"] == "update_settings"
        assert mock_llm.last_model == "claude-opus-5-5-high"

        hist = client.get("/api/v1/studio/chat/default").json()["messages"]
        assert len(hist) == 2

        # 7. Clear chat rotates epoch without deleting audit trail in kernel store
        assert client.delete("/api/v1/studio/chat/default").status_code == 200
        assert client.get("/api/v1/studio/chat/default").json()["messages"] == []

        # 8. Linear 1-20 distinct scripts + auto_duration under 30s ceiling (21s & 25s in prompt)
        prev_llm_calls = mock_llm.calls
        multi_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "references": {
                    "protagonist": str(huahua),
                    "storefront": str(storefront),
                    "lobby": str(lobby),
                    "reference_audio": str(long_audio),
                },
                "regions": ["新加坡"],
                "variants_per_region": 5,
                "llm_model": "agy:claude-opus-5-5",
                "reasoning_effort": "high",
                "duration": 30,
                "auto_duration": True,
                "plan_only": True,
            },
        )
        assert multi_resp.status_code == 200
        multi_run_id = multi_resp.json()["run_id"]
        multi_batch = _wait_run(multi_run_id)
        assert multi_batch["status"] == "planned"
        assert multi_batch["auto_duration"] is True
        assert multi_batch["variants_per_region"] == 5
        assert len(multi_batch["jobs"]) == 5
        assert [j["variant"] for j in multi_batch["jobs"]] == [1, 2, 3, 4, 5]
        assert len({j["title"] for j in multi_batch["jobs"]}) == 5
        durs = [int(j["duration"]) for j in multi_batch["jobs"]]
        assert all(18 <= d < 30 for d in durs)
        assert len(set(durs)) >= 2  # Distinct durations per script (e.g. 21s & 25s)!
        for j in multi_batch["jobs"]:
            assert f"【本条视频总时长：{j['duration']}秒" in j["video_prompt"]
        assert mock_llm.calls - prev_llm_calls == 3

        # Produce just job #2 (25s) and verify LibTV receives 25s (NOT 30s cap!) and prompt states 25秒
        job2 = multi_batch["jobs"][1]
        prev_durs_len = len(mock_libtv.recorded_durations)
        p2 = client.post(
            f"/api/v1/studio/batches/{multi_run_id}/produce",
            json={"only_job_id": job2["id"], "edits": {}, "references": {}},
        )
        assert p2.status_code == 200
        _wait_run(multi_run_id)
        assert len(mock_libtv.recorded_durations) == prev_durs_len + 1
        assert mock_libtv.recorded_durations[-1] == job2["duration"]
        assert mock_libtv.recorded_durations[-1] < 30
        assert f"【本条视频总时长：{job2['duration']}秒" in mock_libtv.recorded_prompts[-1]

        # 9. Dynamic range 25-28s (strictly under 30s ceiling) clamps every job cleanly inside 25..28s
        range_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "regions": ["新加坡"],
                "variants_per_region": 4,
                "use_fallback_planner": True,
                "min_duration": 25,
                "duration": 28,
                "auto_duration": True,
                "plan_only": True,
            },
        )
        assert range_resp.status_code == 200
        range_batch = _wait_run(range_resp.json()["run_id"])
        assert range_batch["min_duration"] == 25
        assert range_batch["duration"] == 28
        assert len(range_batch["jobs"]) == 4
        for j in range_batch["jobs"]:
            assert 25 <= int(j["duration"]) <= 28
            assert f"【本条视频总时长：{j['duration']}秒" in j["video_prompt"]

        # 10. Clamping upper bound at 20 (each video gets its own unique copywriting)
        max_resp = client.post(
            "/api/v1/studio/batches",
            json={
                "regions": ["新加坡"],
                "variants_per_region": 25,
                "use_fallback_planner": True,
                "duration": 21,
                "plan_only": True,
            },
        )
        assert max_resp.status_code == 200
        max_batch = _wait_run(max_resp.json()["run_id"])
        assert max_batch["variants_per_region"] == 20
        assert len(max_batch["jobs"]) == 20
        assert [j["variant"] for j in max_batch["jobs"]] == list(range(1, 21))

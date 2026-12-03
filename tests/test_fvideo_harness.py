"""End-to-end deterministic tests for FVideo Google ADK workflow & Pi Agent harness."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from adk_production_workflow import (
    adk_version,
    detect_prompt_ref_slots,
    is_agy_model,
    list_llm_models,
    resolve_agy_model,
    run_adk_production_async,
    validate_sop_item,
)
from cache_guard import MAX_RETRIES, ManifestStore, make_key
from libtv_client import build_video_node_args
from master_templates import get_master_template, list_master_template_summaries
from media_ops import find_bin, find_codex_bin, gate_check_video, prepare_reference_audio, probe_media
from region_presets import get_region_profile


class TestFVideoHarness(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_dummy_image(self, name: str) -> Path:
        # Minimal valid 1x1 PNG
        p = self.tmp_dir / name
        p.write_bytes(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
            b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        return p

    def _make_sine_audio(self, name: str, seconds: int) -> Path:
        ffmpeg = find_bin("ffmpeg")
        self.assertIsNotNone(ffmpeg, "ffmpeg must be installed")
        p = self.tmp_dir / name
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={seconds}",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(p),
            ],
            check=True,
            capture_output=True,
        )
        return p

    def test_cache_guard_idempotency_and_retry_escalation(self) -> None:
        store = ManifestStore(self.tmp_dir / "manifest.json")
        ref = self._make_dummy_image("huahua.png")
        artifact = self.tmp_dir / "out.mp4"
        artifact.write_bytes(b"fake-video-bytes")

        k1 = make_key("libtv.mixed2video", "seedance_2_5", "花花探店", [ref], {"ratio": "9:16", "duration": 10})
        k2 = make_key("libtv.mixed2video", "seedance_2_5", "花花探店", [ref], {"ratio": "9:16", "duration": 10})
        self.assertEqual(k1, k2)
        self.assertIsNone(store.check_cache(k1))

        store.save_cache(k1, "job1", "libtv.seedance_2_5", str(artifact))
        hit = store.check_cache(k1)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["artifact"], str(artifact))

        r1 = store.record_attempt("step_x", "failed", error="err1")
        self.assertFalse(r1["escalated"])
        r2 = store.record_attempt("step_x", "failed", error="err2")
        self.assertTrue(r2["escalated"])
        self.assertEqual(r2["status"], "escalated")
        self.assertEqual(r2["attempts"], MAX_RETRIES)

    def test_libtv_args_and_resolution_normalization(self) -> None:
        args_sd = build_video_node_args(
            model_id="seedance_2_5",
            prompt="素材对应：图片1是主人公花花，图片2是门头，图片3是大厅，音频1是参考声线。",
            resolution="720P",
            ratio="9:16",
            duration=10,
            project_id="proj_123",
            node_name="FVideo-tw",
            ref_node_keys=["k1", "k2", "k3", "k4"],
        )
        self.assertIn("model=Seedance 2.5", args_sd)
        self.assertIn("resolution=720p", args_sd)
        self.assertIn("modeType=mixed2video", args_sd)
        self.assertEqual(args_sd.count("--left"), 4)

        args_wan = build_video_node_args(
            model_id="wan_3_0",
            prompt="测试提示词",
            resolution="720p",
            ratio="16:9",
            duration=15,
            project_id="proj_123",
            node_name="FVideo-sg",
            ref_node_keys=["k1", "k2", "k3", "k4"],
        )
        self.assertIn("model=Wan 3.0", args_wan)
        self.assertIn("resolution=720P", args_wan)

        # Verify MAGI-2 exact LibTV contract (1080p only, no enableSound / enablePortraitCheck)
        args_magi = build_video_node_args(
            model_id="magi_2",
            prompt="拾花集 2.1 SOP 精细提示词",
            resolution="720p",
            ratio="adaptive",
            duration=21,
            project_id="proj_123",
            node_name="FVideo-magi",
            ref_node_keys=["k1", "k2", "k3", "k4"],
            enable_sound=True,
            count=2,
            enable_portrait_check=True,
        )
        self.assertIn("model=MAGI-2", args_magi)
        self.assertIn("resolution=1080p", args_magi)
        self.assertIn("ratio=9:16", args_magi)
        self.assertIn("count=2", args_magi)
        self.assertFalse(any(a.startswith("enableSound=") for a in args_magi))
        self.assertFalse(any(a.startswith("enablePortraitCheck=") for a in args_magi))

    def test_sop_21_quality_gate_rejects_violations(self) -> None:
        sg = get_region_profile("新加坡")
        bad_item = {
            "hook": "周末不知道去哪里，就跟花花来这家看看！",
            "copywriting": "周末不知道去哪里，来四会看A货翡翠图册，评论区扣666，省溢价。",
            "video_prompt": "图片1花花展示糯种通货，绝不张大嘴。",
        }
        issues = validate_sop_item(bad_item, 1, sg, 21)
        joined = "\n".join(issues)
        self.assertIn("前3秒", joined)
        self.assertIn("禁用", joined)
        self.assertIn("阿拉伯数字", joined)
        self.assertIn("降质词", joined)
        self.assertIn("图片2", joined)
        self.assertIn("no music", joined)
        self.assertIsNotNone(find_codex_bin())

        # Anti-telegraphic & 翡翠 vs 玉 (和田玉) hard gate
        tw = get_region_profile("台湾")
        choppy_item = {
            "hook": "台灣愛玉姊妹，專櫃先等等",
            "copywriting": "台灣愛玉姊妹，專櫃先等等，廣東源頭直營，超過三百坪，天然翡翠，水頭超清亮，一件也算，產地批發價，幾千塊新台幣，就挑得到，附權威證書，留言寫翡翠，免費傳妳，最新畫冊跟報價，拾花集珠寶，拾花集裡，拾美好。",
            "video_prompt": "@图片1 花花；@图片2 拱顶大展厅；@音频3 干声。全程 no music。镜头1：" + ("精细描写" * 220),
        }
        choppy_issues = "\n".join(validate_sop_item(choppy_item, 1, tw, 21))
        self.assertIn("电报清单体", choppy_issues)
        self.assertIn("混为一谈", choppy_issues)
        self.assertIn("愛玉", choppy_issues)

        # AG 反重力 (agy) model catalog & effort resolution
        llms = list_llm_models()
        agy_ids = {m["id"] for m in llms if m["provider"] == "agy"}
        self.assertIn("agy:gemini-4-neon", agy_ids)
        self.assertIn("agy:claude-opus-5-5", agy_ids)
        self.assertTrue(is_agy_model("agy:claude-opus-5-5"))
        self.assertEqual(resolve_agy_model("agy:gemini-4-neon", "xhigh"), "gemini-4-neon-xhigh")
        self.assertEqual(resolve_agy_model("agy:claude-opus-5-5", "xhigh"), "claude-opus-5-5-high")

        # Flexible 3-ref vs 4-ref prompt detection
        prompt_3ref = "@图片1 花花；@图片2 拱顶大展厅；@音频3 干声。全程 no music。"
        prompt_4ref = "@图片1 花花；@图片2 门头；@图片3 拱顶大展厅；@音频1 干声。全程 no music。"
        self.assertEqual(detect_prompt_ref_slots(prompt_3ref), ["protagonist", "lobby", "reference_audio"])
        self.assertEqual(
            detect_prompt_ref_slots(prompt_4ref),
            ["protagonist", "storefront", "lobby", "reference_audio"],
        )

    def test_24_master_templates_parser_and_direct_taiwan_load(self) -> None:
        summaries = list_master_template_summaries()
        self.assertEqual(len(summaries), 24)
        ids = {s["id"] for s in summaries}
        self.assertIn("P01", ids)
        self.assertIn("P12", ids)
        self.assertIn("Z01", ids)
        self.assertIn("Z12", ids)

        z05 = get_master_template("Z05")
        self.assertIsNotNone(z05)
        self.assertEqual(z05["duration"], 22)
        self.assertEqual(z05["ref_mode"], 3)
        self.assertIn("掀", z05["title"])
        self.assertEqual(
            detect_prompt_ref_slots(z05["video_prompt"]),
            ["protagonist", "lobby", "reference_audio"],
        )

        # Direct Taiwan master template load via Google ADK workflow (zero LLM call, passes SOP 2.1 gate)
        store = ManifestStore(self.tmp_dir / "tpl_manifest.json")
        batch = asyncio.run(
            run_adk_production_async(
                cfg={
                    "references": {},
                    "regions": ["台湾"],
                    "variants_per_region": 1,
                    "template_id": "Z05",
                    "direct_load_taiwan_template": True,
                    "duration": 22,
                    "ratio": "9:16",
                    "model_id": "magi_2",
                    "resolution": "1080p",
                    "brand_brief": "",
                    "plan_only": True,
                },
                store=store,
                prepared_audio_dir=self.tmp_dir / "prep",
                project_root=PROJECT_ROOT,
                enriched_env={},
                execute_fn=lambda s, b: b,
                emit_fn=lambda *a, **kw: None,
            )
        )
        self.assertEqual(len(batch["jobs"]), 1)
        job = batch["jobs"][0]
        self.assertIn("[Z05]", job["title"])
        self.assertEqual(job["video_prompt"], z05["video_prompt"])

    def test_audio_trim_and_video_gate_check(self) -> None:
        long_audio = self._make_sine_audio("long_ref.mp3", 33)
        res = prepare_reference_audio(long_audio, self.tmp_dir / "trimmed")
        self.assertTrue(res["trimmed"])
        self.assertLessEqual(res["duration_sec"], 29.0)

        ffmpeg = find_bin("ffmpeg")
        sample_mp4 = self.tmp_dir / "sample.mp4"
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=360x640:d=3",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=3",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(sample_mp4),
            ],
            check=True,
            capture_output=True,
        )
        meta = probe_media(sample_mp4)
        self.assertTrue(meta["has_video"])
        self.assertTrue(meta["has_audio"])
        gate = gate_check_video(sample_mp4)
        self.assertTrue(gate["passed"])

    def test_google_adk_sequential_parallel_loop_workflow(self) -> None:
        self.assertTrue(adk_version())
        img1 = self._make_dummy_image("huahua.png")
        img2 = self._make_dummy_image("door.png")
        img3 = self._make_dummy_image("lobby.png")
        aud = self._make_sine_audio("voice.mp3", 6)

        store = ManifestStore(self.tmp_dir / "adk_manifest.json")
        events: list[tuple[str, dict]] = []

        def emit(event: str, **payload: object) -> None:
            events.append((event, dict(payload)))

        cfg = {
            "references": {
                "protagonist": str(img1),
                "storefront": str(img2),
                "lobby": str(img3),
                "reference_audio": str(aud),
            },
            "regions": ["台湾", "新加坡", "香港", "美国"],
            "variants_per_region": 1,
            "duration": 10,
            "ratio": "9:16",
            "model_id": "seedance_2_5",
            "resolution": "720p",
            "brand_brief": "高端养生SPA门店，新客首单体验价优惠",
            "plan_only": True,
            "use_fallback_planner": True,
        }

        batch = asyncio.run(
            run_adk_production_async(
                cfg=cfg,
                store=store,
                prepared_audio_dir=self.tmp_dir / "prep_audio",
                project_root=PROJECT_ROOT,
                enriched_env={},
                execute_fn=lambda s, b: b,
                emit_fn=emit,
            )
        )
        self.assertEqual(len(batch["jobs"]), 4)
        self.assertEqual([j["region"] for j in batch["jobs"]], ["台湾", "新加坡", "香港", "美国"])
        for job in batch["jobs"]:
            for tok in ("图片1", "图片2", "图片3", "音频1"):
                self.assertIn(tok, job["video_prompt"])
        event_names = [e[0] for e in events]
        self.assertIn("adk_stage", event_names)
        self.assertIn("plan_ready", event_names)
        self.assertIn("batch_done", event_names)

    def test_pi_agent_harness_roundtrip(self) -> None:
        payload = self.tmp_dir / "pi_payload.json"
        payload.write_text(
            json.dumps(
                {
                    "message": "记住我们主打台湾和新加坡探店",
                    "workspace_context": {"regions": ["台湾", "新加坡"]},
                    "offline_fallback": True,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        node = find_bin("node")
        self.assertIsNotNone(node)
        proc = subprocess.run(
            [node, str(PROJECT_ROOT / "pi_agent" / "pi_director_harness.mjs"), "chat", "--payload", str(payload)],
            capture_output=True,
            text=True,
            check=True,
        )
        lines = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
        self.assertTrue(any(l.get("event") == "assistant_reply" for l in lines))
        # Reset test session so real user starts clean
        subprocess.run(
            [node, str(PROJECT_ROOT / "pi_agent" / "pi_director_harness.mjs"), "reset"],
            check=True,
            capture_output=True,
        )


if __name__ == "__main__":
    unittest.main()

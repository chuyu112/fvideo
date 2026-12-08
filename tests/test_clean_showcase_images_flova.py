from __future__ import annotations

import asyncio
import json
import shutil
import struct
import subprocess
import sys
import zlib
from dataclasses import replace
from pathlib import Path

import pytest

from scripts import clean_showcase_images_flova as cleaner
from workflows.product_showcase_library import load_showcase_prompt_library


def reply(data=None, code=0):
    return {"_exit": int(code != 0), "code": code, "data": data or {}}


def run_result(artifact=None, **fields):
    return reply(
        {
            "status": "completed",
            "terminal": True,
            "stream_chat_id": "s_live",
            "assistant_messages": [
                {
                    "contents": [{"type": "text", "text": "使用 Seedream 5.5 完成。"}],
                    "artifacts": [artifact] if artifact else [],
                }
            ],
            **fields,
        }
    )


def image_artifact(model=cleaner.MODEL_KEY):
    return {
        "resource_id": "r_new",
        "media_type": "image",
        "status": "success",
        "model_key": model,
        "resource_url": "https://cdn.example/image?token=temporary",
    }


class FakeFlova:
    def __init__(self, results=None, image=None):
        self.results = list(results or [run_result(image_artifact())])
        self.image = image
        self.submissions = []
        self.downloads = 0
        self.uploads = 0
        self.waiting = 0
        self.peak = 0

    async def read(self, *args):
        if args[:2] == ("project", "create"):
            project_id = args[3].rsplit("-", 1)[1]
            return {"project_id": project_id, "project_url": f"https://www.flova.ai/project/?id={project_id}"}
        if args[:2] == ("project", "resources"):
            return {"groups": [{"resources": [{"resource_id": "existing_image"}]}]}
        if args[:2] == ("resource", "info"):
            return {"resource": image_artifact()}
        raise AssertionError(args)

    async def command(self, *args, **kwargs):
        if args[:2] == ("run", "current"):
            return reply(code="no_active_run")
        if args[:2] == ("run", "status"):
            return reply({"terminal": True, "stream_chat_id": "s_live"})
        if args[:2] == ("run", "result"):
            return self.results.pop(0)
        assert args[0] == "run"
        assert "--no-progress-previews" in args
        assert "--no-wait" not in args
        self.submissions.append(args)
        kwargs["progress"]("stream_chat_id=s_live")
        return self.results.pop(0)

    async def upload(self, item):
        self.uploads += 1
        return {"code": 0, "data": {"file_url": "https://cdn.example/input?token=temporary"}}

    async def download(self, url, file):
        assert url == image_artifact()["resource_url"]
        self.downloads += 1
        shutil.copyfile(self.image, file)


@pytest.fixture(scope="module")
def images(tmp_path_factory):
    folder = tmp_path_factory.mktemp("images")

    def make(name, dimensions):
        path = folder / name
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=size={dimensions}",
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(path),
            ],
            capture_output=True,
            check=True,
        )
        return path

    return {
        "original": make("original.jpg", "720x1280"),
        "valid": make("valid.jpg", "2048x1536"),
        "low": make("low.jpg", "1200x900"),
        "portrait_2k": make("portrait.jpg", "1152x2048"),
    }


@pytest.fixture
def input_library(tmp_path, images):
    root = tmp_path
    source = root / cleaner.SOURCE_DIR / "ps_001_source.jpg"
    source.parent.mkdir(parents=True)
    shutil.copyfile(images["original"], source)
    catalog = root / cleaner.PROMPTS_FILE
    cleaner.atomic_json(
        catalog,
        {
            "prompts": [
                {
                    "id": "ps_001",
                    "approved_image": str(source.relative_to(root)),
                    "category": "macro_single",
                    "title_zh": "翡翠吊坠",
                    "jadeite_categories": ["翡翠吊坠"],
                    "jadeite_colors": ["满绿"],
                    "surface_and_lighting": "漫射柜灯",
                    "t2v_prompt_zh": "保持历史字段",
                    "t2v_prompt_en": "Keep historical field",
                    "camera_movement": "EXCLUDED_CAMERA_MOVEMENT",
                }
            ]
        },
    )
    return root, cleaner.load_items(root, count=1)["ps_001"]


def test_all_prompts_and_specific_material_rules():
    data = load_showcase_prompt_library()
    items = cleaner.load_items(cleaner.ROOT, include_supplements=False)
    assert len(items) == 170
    assert len({item.key for item in items.values()}) == 170
    assert {len(batch) for batch in cleaner.group_items(list(items.values()), "all").values()} == {10}
    assert [
        item.id for item in cleaner.group_items([items[id_] for id_ in cleaner.DEFAULT_PILOT_IDS], "pilot")["pilot"]
    ] == list(cleaner.DEFAULT_PILOT_IDS)
    for row in data["prompts"]:
        prompt = cleaner.build_prompt({**row, "camera_movement": "EXCLUDED_CAMERA_MOVEMENT"})
        assert all(
            term in prompt for term in ("Seedream 5.5", "4:3", "2K", "去字幕", "去水印", "去特效", "去贴图", "禁止视频")
        )
        assert "EXCLUDED_CAMERA_MOVEMENT" not in prompt
        assert 450 <= len(prompt) <= 900
        assert cleaner.CATEGORY_RULES[row["category"]] in prompt
    for id_ in cleaner.CERTIFICATES:
        assert "二维码、红章" in items[id_].prompt
    for item in items.values():
        for brand in ("锦蝉珠宝", "拾花集珠宝"):
            assert (brand in item.prompt) == (item.id in cleaner.BRAND_REPLACEMENT_IDS)
    for id_ in cleaner.PANELS:
        assert "三分屏拼缝" in items[id_].prompt
    assert "3:4 竖幅" in items["ps_054"].prompt


def test_tray_restaging_replaces_original_presentation_rules():
    prompt = cleaner.build_prompt(
        {
            "id": "ps_171",
            "category": "hand_body_wearing",
            "supplement_cleanup": "保留手掌姿势、指甲和木盘。",
            "black_velvet_tray": "保留掌中全部蛋面戒指。",
        }
    )
    assert 450 <= len(prompt) <= 900
    assert all(term in prompt for term in ("Seedream 5.5", "4:3", "2K", "黑色丝绒浅首饰盘", "移去原来的手"))
    assert "保留掌中全部蛋面戒指" in prompt
    assert "保留手掌姿势" not in prompt
    assert cleaner.CATEGORY_RULES["hand_body_wearing"] not in prompt


@pytest.mark.asyncio
async def test_supplement_dedup_allows_deliberate_design_reference(input_library, images):
    root, original = input_library
    path = root / cleaner.SUPPLEMENT_DIR / "ps_002_横幅补充.png"
    path.parent.mkdir()
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(images["valid"]), "-frames:v", "1", str(path)],
        check=True,
        capture_output=True,
    )
    row = {
        "id": "ps_002",
        "title_zh": "横幅补充",
        "category": "macro_single",
        "approved_image": str(path.relative_to(root)),
        "jadeite_categories": ["翡翠吊坠"],
        "jadeite_colors": ["满绿"],
        "surface_and_lighting": "绒面柔光",
        "supplement_cleanup": "保留原排布。",
        "wide_source": True,
    }
    design = {
        "id": "ps_003",
        "title_zh": "白冰净瓶观音",
        "creative_reference": "ps_002",
        "design_spec": "直角圆肩观音牌，单手持细口圆腹净瓶，银色素环。浅灰细绒作背景，柜台侧灯完整照亮玉件。",
        "pure_color_rule": "纯净均匀近无色，禁飘花和杂色。",
    }
    catalog = root / cleaner.SUPPLEMENT_FILE
    cleaner.atomic_json(catalog, {"prompts": [row, design]})
    items = cleaner.load_items(root, count=1)
    assert items[original.id].key == original.key
    still, generated = items["ps_002"], items["ps_003"]
    assert "上下两侧" in still.prompt
    assert generated.is_design and generated.source == still.source
    assert generated.key != still.key and generated.output != still.output
    flova = FakeFlova(image=images["valid"])
    manifest = cleaner.Manifest(root)
    assert not await cleaner.Batch(root, manifest, flova).run({"design": [generated]}, 1)
    assert cleaner.sync_prompts(root, items, manifest) == 0
    decisions = root / cleaner.WORK_DIR / "review_decisions.json"
    cleaner.atomic_json(decisions, {generated.id: {"status": "PASS", "output_sha256": cleaner.sha(generated.output)}})
    assert cleaner.sync_prompts(root, items, manifest) == 1
    published = cleaner.read_json(root / cleaner.PROMPTS_FILE, {})
    assert published["supplemental_cleaned_4x3"][0]["id"] == generated.id
    assert len(published["prompts"]) == 1
    duplicate = path.with_name("ps_004_重复原图.png")
    shutil.copyfile(path, duplicate)
    cleaner.atomic_json(
        catalog,
        {
            "prompts": [
                row,
                design,
                {**row, "id": "ps_004", "approved_image": str(duplicate.relative_to(root))},
            ]
        },
    )
    with pytest.raises(cleaner.Halt, match="补充原图重复"):
        cleaner.load_items(root, count=1)


@pytest.mark.asyncio
async def test_cache_skips_charge_and_preserves_source(input_library, images):
    root, item = input_library
    before = (item.source.read_bytes(), item.source.stat().st_mtime_ns, tuple(item.source.parent.iterdir()))
    flova = FakeFlova(image=images["valid"])
    manifest = cleaner.Manifest(root)
    assert not await cleaner.Batch(root, manifest, flova).run({"pilot": [item]}, 1)
    cached = cleaner.Batch(root, cleaner.Manifest(root), flova)
    assert not await cached.run({"pilot": [item]}, 1)
    assert cached.counts["skipped_cache"] == 1
    assert flova.uploads == flova.downloads == len(flova.submissions) == 1
    assert before == (item.source.read_bytes(), item.source.stat().st_mtime_ns, tuple(item.source.parent.iterdir()))
    saved = manifest.path.read_text()
    assert "https://" not in saved and "http://" not in saved and "token=" not in saved
    assert cleaner.validate_image(item.output) == (2048, 1536)
    item.output.write_bytes(b"bad cache")
    assert not cleaner.current_output(item, manifest.rows[item.id])


@pytest.mark.asyncio
async def test_bad_aspect_retries_once_and_escalates(input_library, images):
    root, item = input_library
    flova = FakeFlova([run_result(image_artifact()), run_result(image_artifact())], images["portrait_2k"])
    manifest = cleaner.Manifest(root)
    assert await cleaner.Batch(root, manifest, flova).run({"pilot": [item]}, 1)
    assert len(flova.submissions) == 2
    assert "纠偏" in flova.submissions[1][3]
    assert "画幅错误" in flova.submissions[1][3]
    assert manifest.rows[item.id]["status"] == "escalated"
    assert not item.output.exists()
    assert await cleaner.Batch(root, manifest, flova).run({"pilot": [item]}, 1)
    assert len(flova.submissions) == 2
    with pytest.raises(cleaner.RejectedImage, match="2K"):
        cleaner.validate_image(images["low"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "flova_response",
    [
        run_result(
            pending_actions=[{"blocking": True, "action_id": "a1", "message": "https://cdn.example/?token=abc"}]
        ),
        reply(code="insufficient_credits"),
        reply(code="membership_required"),
    ],
)
async def test_human_actions_stop_submissions_immediately(input_library, flova_response):
    root, item = input_library
    flova = FakeFlova([flova_response])
    manifest = cleaner.Manifest(root)
    later = replace(item, id="ps_002")
    assert await cleaner.Batch(root, manifest, flova).run({"pilot": [item, later]}, 1)
    assert len(flova.submissions) == 1
    assert manifest.rows[item.id]["status"] == "waiting_user"
    assert later.id not in manifest.rows
    assert "https://" not in manifest.path.read_text()


@pytest.mark.asyncio
async def test_shards_are_serial_and_worker_limit_is_respected(input_library, monkeypatch):
    root, item = input_library
    batch = cleaner.Batch(root, cleaner.Manifest(root), FakeFlova())
    active, seen = set(), []
    reached_two = asyncio.Event()

    async def process(item, shard, **kwargs):
        assert shard not in active
        active.add(shard)
        seen.append((shard, item.id, len(active)))
        assert len(active) <= 2
        if len(active) == 2:
            reached_two.set()
        await asyncio.wait_for(reached_two.wait(), 1)
        await asyncio.sleep(0.01)
        active.remove(shard)

    monkeypatch.setattr(batch, "process", process)
    batches = {key: [replace(item, id=key + n) for n in "12"] for key in ("B01", "B02", "B03")}
    assert not await batch.run(batches, 2)
    assert max(size for _, _, size in seen) == 2
    assert [id_ for key, id_, _ in seen if key == "B01"] == ["B011", "B012"]


@pytest.mark.asyncio
async def test_recover_existing_run_without_resubmitting(input_library, images):
    root, item = input_library
    flova = FakeFlova(image=images["valid"])
    manifest = cleaner.Manifest(root)
    manifest.update(
        item,
        status="running",
        project_id="P",
        stream_chat_id="s_live",
        attempts=1,
        cache_key=item.key,
        existing_resources=[],
    )
    assert not await cleaner.Batch(root, manifest, flova).run({"P": [item]}, 1, recover_only=True)
    assert flova.downloads == 1
    assert not flova.submissions
    assert manifest.rows[item.id]["status"] == "done"


@pytest.mark.asyncio
async def test_model_verification_rejects_fallback_even_if_chat_claims_success(input_library, images):
    root, item = input_library
    flova = FakeFlova([run_result(image_artifact("Seedream 5.0 Pro"))], images["valid"])
    manifest = cleaner.Manifest(root)
    errors = await cleaner.Batch(root, manifest, flova).run({"pilot": [item]}, 1)
    assert "无法证实" in errors[0]
    assert manifest.rows[item.id]["attempts"] == 1
    assert flova.downloads == 0
    assert not item.output.exists()


@pytest.mark.asyncio
async def test_flova_png_provenance_preserved_when_cli_omits_model(input_library, images):
    root, item = input_library
    path = root / "provider.png"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(images["valid"]), "-frames:v", "1", str(path)],
        check=True,
        capture_output=True,
    )
    xml = (
        '<x xmlns:f="https://www.flova.ai/ns/provenance/1.0/">'
        "<f:project_id>Pilot6</f:project_id><f:resource_id>r_new</f:resource_id>"
        "<f:recipeModelKey>image_seedream_5_5</f:recipeModelKey></x>"
    )
    packet = b"XML:com.adobe.xmp\x00\x00\x00\x00\x00" + xml.encode()
    chunk = struct.pack(">I", len(packet)) + b"iTXt" + packet + struct.pack(">I", zlib.crc32(b"iTXt" + packet))
    png = path.read_bytes()
    path.write_bytes(png[:33] + chunk + png[33:])

    class LegacyFlova(FakeFlova):
        async def read(self, *args):
            if args[:2] == ("resource", "info"):
                return {"resource": {"resource_url": image_artifact()["resource_url"]}}
            return await super().read(*args)

    artifact = image_artifact()
    artifact.pop("model_key")
    manifest = cleaner.Manifest(root)
    flova = LegacyFlova([run_result(artifact)], path)
    assert not await cleaner.Batch(root, manifest, flova).run({"pilot": [item]}, 1)
    assert manifest.rows[item.id]["model_evidence"] == "flova_png_xmp"
    assert item.output.read_bytes() == path.read_bytes()
    assert cleaner.png_model_key(item.output, "Pilot6", "r_unrelated") is None


@pytest.mark.asyncio
async def test_metadata_sync_requires_pass_bound_to_current_file(input_library, images):
    root, item = input_library
    flova = FakeFlova(image=images["valid"])
    manifest = cleaner.Manifest(root)
    assert not await cleaner.Batch(root, manifest, flova).run({"pilot": [item]}, 1)
    decisions = root / cleaner.WORK_DIR / "review_decisions.json"
    old = json.loads((root / cleaner.PROMPTS_FILE).read_text())["prompts"][0]
    cleaner.atomic_json(decisions, {item.id: {"status": "PASS", "output_sha256": "stale"}})
    assert cleaner.sync_prompts(root, {item.id: item}, manifest) == 0
    cleaner.atomic_json(decisions, {item.id: {"status": "PASS", "output_sha256": cleaner.sha(item.output)}})
    assert cleaner.sync_prompts(root, {item.id: item}, manifest) == 1
    new = json.loads((root / cleaner.PROMPTS_FILE).read_text())["prompts"][0]
    assert new["cleaned_4x3_size"] == "2048x1536"
    assert all(new[key] == value for key, value in old.items())


@pytest.mark.asyncio
async def test_opaque_upload_envelope_uses_inherited_pipe(tmp_path):
    child = tmp_path / "accept.py"
    child.write_text(
        "import json,sys\n"
        "with open(sys.argv[-1]) as file:\n"
        "    accepted=json.load(file)['data']['file_url'].endswith('token=example')\n"
        "print(json.dumps({'code': 0, 'data': {'accepted': accepted}}))\n"
    )
    cli = cleaner.Flova(sys.executable)
    result = await cli.command(str(child), attachment={"data": {"file_url": "https://cdn.example/?token=example"}})
    assert cleaner.ok(result)
    assert cleaner.data_of(result) == {"accepted": True}
    assert set(tmp_path.iterdir()) == {child}


def test_real_workspace_files_are_ignored_and_originals_are_unique():
    for folder in [cleaner.OUTPUT_DIR, cleaner.WORK_DIR, cleaner.SOURCE_DIR, cleaner.SUPPLEMENT_DIR]:
        path = Path(folder) / "probe"
        subprocess.run(["git", "check-ignore", "-q", "--", str(path)], cwd=cleaner.ROOT, check=True)

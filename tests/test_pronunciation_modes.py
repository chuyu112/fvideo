"""Offline desktop flow for optional Mandarin reading cues in showroom prompts."""
from __future__ import annotations

import pytest

from server.studio_recreate import local_copy
from tests.test_copy_studio import desktop as desktop
from tests.test_copy_studio import short_copy, submit, writer
from tests.test_narrative_skeletons import STUDIO, _copy, _wait_batch
from workflows import shihuaji_assets as assets
from workflows.storyboard_format import SHOT_RE

GUIDE = "【读音指导，不念提示】"
PIVOT = "我挑了一枚平安扣。"
PENDANT = "píng'ānkòu"
BLESSING = "fúlùshuāngquán"


def _script(*, cantonese=False):
    script = _copy({}, market="hk") if cantonese else short_copy()
    pivot = "拾花集珠寶將同款平安扣放埋一齊。" if cantonese else PIVOT
    script.update(pivot_line=pivot, copywriting=script["guest_copy"] + pivot + script["spokesperson_copy"])
    return script


def _check_prompt(job, mode, copy, *, expected=PENDANT, cantonese=False):
    from workflows.pronunciation import SHOT_CUE_PREFIX, strip_reading_guides
    prompt = job["video_prompt"]
    assert job["copywriting"] == copy
    assert not assets.validate_shot_dialogue(prompt, copy, keep_opening=True)
    if mode == "off" or cantonese:
        assert GUIDE not in prompt and SHOT_CUE_PREFIX not in prompt and PENDANT not in prompt
    else:
        assert prompt.count(GUIDE) == 1
        before, shots = prompt.split("【逐镜分镜】", 1)
        [guide] = [line for line in before.splitlines() if line.startswith(GUIDE)]
        # Top guide stays short (no wall-of-pinyin); actual pinyin sits right above each shot's dialogue outside quotes.
        assert "各镜台词正上方括号内的拼音" in guide and expected not in guide
        cue_lines = "\n".join(line for line in shots.splitlines() if line.startswith(SHOT_CUE_PREFIX))
        assert expected in cue_lines
        # Stripped dialogue lines never contain pinyin inside quotes.
        assert expected not in strip_reading_guides(shots)
        # Full mode also covers ordinary words in the opening and closing.
        for part in ("xīnjiāpō", "liúyán"):
            assert (part in cue_lines) == (mode == "full")
    if not cantonese:
        assert job["pronunciation_mode"] == mode


@pytest.mark.parametrize("requested", [None, "terms", "off", "full"])
def test_desktop_plan_reloads_mode_without_annotating_dialogue_or_subtitles(desktop, requested):
    client, _, provider = desktop
    provider.response_factory = writer(lambda _: _script())
    options = {"pronunciation_mode": requested} if requested else {}
    [(job, url)] = submit(client, **options)
    assert job["status"] == "planned", job.get("error")
    batch = client.get(url.split("/jobs/")[0]).json()["batch"]
    mode = requested or "terms"
    _check_prompt(batch["jobs"][0], mode, _script()["copywriting"])
    assert batch["pronunciation_mode"] == mode
    response = client.get(url + "/subtitles")
    assert response.status_code == 200, response.text
    subtitles = response.json()["files"]["subtitles.ass"]
    assert "平安扣" in subtitles and GUIDE not in subtitles and "píng" not in subtitles
    assert provider.call_count == 2


def test_switch_mode_locally_then_edit_speech_and_regenerate_shots(desktop):
    client, _, provider = desktop
    provider.response_factory = writer(lambda _: _script())
    [(job, url)] = submit(client)
    assert job["status"] == "planned", job.get("error")
    original = job["copywriting"]
    from workflows.pronunciation import strip_reading_guides
    shots = strip_reading_guides(job["video_prompt"]).split("【逐镜分镜】", 1)[1]
    for mode in ("off", "full"):
        response = client.patch(url, json={"pronunciation_mode": mode})
        assert response.status_code == 200, response.text
        saved = response.json()["job"]
        _check_prompt(saved, mode, original)
        assert strip_reading_guides(saved["video_prompt"]).split("【逐镜分镜】", 1)[1] == shots
        assert provider.call_count == 2

    updated = original.replace(PIVOT, "我喜欢福禄双全的寓意。")
    response = client.patch(url, json={"copywriting": updated, "sync_prompt": True, "sync_mode": "inplace"})
    assert response.status_code == 200, response.text
    saved = response.json()["job"]
    _check_prompt(saved, "full", updated, expected=BLESSING)
    assert PENDANT not in saved["video_prompt"]
    subtitles = client.get(url + "/subtitles").json()["files"]["subtitles.ass"]
    assert "福禄双全" in subtitles and "平安扣" not in subtitles and "shuāng" not in subtitles
    assert provider.call_count == 2

    response = client.post(url + "/regenerate-copy", json={"only_stage2": True})
    assert response.status_code == 200, response.text
    fresh = response.json()["job"]
    _check_prompt(fresh, "full", updated, expected=BLESSING)
    assert PENDANT not in fresh["video_prompt"]
    assert provider.call_count == 3


@pytest.mark.parametrize("mode", ["terms", "full"])
def test_hong_kong_keeps_cantonese_even_with_a_recognized_term(desktop, mode):
    client, _, provider = desktop
    provider.response_factory = writer(lambda _: _script(cantonese=True))
    [(job, _)] = submit(client, regions=["香港"], duration=28, pronunciation_mode=mode)
    assert job["status"] == "planned", job.get("error")
    _check_prompt(job, mode, _script(cantonese=True)["copywriting"], cantonese=True)


@pytest.mark.parametrize("mode", ["off", "full"])
def test_history_copy_keeps_source_mode_and_spoken_text(desktop, tmp_path, monkeypatch, mode):
    client, _, provider = desktop
    provider.response_factory = writer(lambda _: _script())
    [(job, url)] = submit(client, pronunciation_mode=mode)
    assert job["status"] == "planned", job.get("error")
    batch = client.get(url.split("/jobs/")[0]).json()["batch"]
    refs = tmp_path / "assets_library" / "refs"
    refs.mkdir(parents=True, exist_ok=True)
    for name in ("protagonist.png", "storefront.png", "lobby.png", "reference_audio.mp3"):
        (refs / name).write_bytes(b"local fixture")
    monkeypatch.setattr("server.studio_recreate.load_ratings", lambda: {})
    draft, _ = local_copy(tmp_path, batch["id"], batch, job, "clone")
    _check_prompt(draft["jobs"][0], mode, job["copywriting"])
    assert draft["pronunciation_mode"] == mode
    assert provider.call_count == 2


def test_editing_one_job_leaves_its_sibling_in_full_mode(desktop):
    client, _, provider = desktop
    scripts = iter([_copy({}, 0), _copy({}, 1)])
    provider.response_factory = writer(lambda _: next(scripts))
    response = client.post(STUDIO + "/batches", json={
        "regions": ["sg"], "variants_per_region": 2, "duration": 26, "auto_duration": False,
        "skeleton_mode": "sequential", "skeleton_start_index": 0, "plan_only": True,
        "pronunciation_mode": "full",
    })
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    batch = _wait_batch(client, run_id)
    first, sibling = batch["jobs"]
    assert first["status"] == sibling["status"] == "planned"
    url = f"{STUDIO}/batches/{run_id}"
    changed = client.patch(f"{url}/jobs/{first['id']}", json={"pronunciation_mode": "off"})
    assert changed.status_code == 200, changed.text
    edited, untouched = client.get(url).json()["batch"]["jobs"]
    _check_prompt(edited, "off", first["copywriting"])
    _check_prompt(untouched, "full", sibling["copywriting"], expected="xīnjiāpō")
    assert untouched["video_prompt"] == sibling["video_prompt"]
    assert provider.call_count == 4


def test_invalid_mode_rejected_before_planning(desktop, monkeypatch):
    client, runtime, provider = desktop
    queued = []
    monkeypatch.setattr(runtime.scheduler, "submit_background", queued.append)
    response = client.post(STUDIO + "/tasks", json={
        "regions": ["新加坡"], "plan_only": True, "pronunciation_mode": "unknown",
    })
    assert response.status_code == 422 and "pronunciation_mode" in response.text
    assert not queued and provider.call_count == 0


def test_full_covers_every_spoken_shot_without_adding_visual_or_silent_cues():
    script = """【逐镜分镜】
镜头 1（0–2 秒）：顧問遞盤。
花花同步對白：「請看這本翡翠圖冊。」
镜头 2（2–3 秒）：翡翠手鐲。
無台詞
镜头 3（3–7 秒）：畫冊內頁。
花花畫外音：「緬甸天然翡翠，種水和圈口。留言666。」"""
    profile = assets.get_region_profile("tw")
    from workflows.pronunciation import strip_reading_guides
    full = assets.ensure_mandarin_voice(script, profile, pronunciation_mode="full")
    assert strip_reading_guides(full).endswith(script)
    assert "（本镜读音不念：qǐngkàn zhèběn fěicuì 图（tú）册（cè）。）\n花花同步對白：「請看這本翡翠圖冊。」" in full
    assert "（本镜读音不念：缅（miǎn）甸（diàn） tiānrán fěicuì，zhǒngshuǐ hé quānkǒu。liúyán liùliùliù。）\n花花畫外音：「緬甸天然翡翠，種水和圈口。留言666。」" in full
    assert "第2镜" not in full and "shǒuzhuó" not in full and "画（huà）册（cè）" not in full
    assert assets.ensure_mandarin_voice(full, profile, pronunciation_mode="full") == full
    terms = assets.ensure_mandarin_voice(full, profile, pronunciation_mode="terms")
    assert "图（tú）册（cè）" in terms and "qǐng kàn" not in terms and "qǐngkàn" not in terms
    assert assets.ensure_mandarin_voice(terms, profile, pronunciation_mode="off").endswith(script)


def test_legacy_copy_and_repeated_terms():
    profile = assets.get_region_profile("sg")
    prompt = assets.ensure_mandarin_voice("画面是葫芦", profile, spoken_copy="图册、畫冊、圖冊，没法比。")
    assert prompt.count("图（tú）册（cè）") == 1 and "画（huà）册（cè）" in prompt and "méifǎbǐ" in prompt
    assert "húlu" not in prompt


def test_conversation_cues_keep_words_and_replace_legacy_reading_rhythm():
    from showroom_copy.language import LEGACY_MANDARIN_VOICE, MANDARIN_VOICE

    lines = '【逐镜分镜】\n镜头 1（0–4 秒）：特写。\n花花画外音：「朋友說，我都不好意思多試。」'
    old = f"【口播语言】{LEGACY_MANDARIN_VOICE}\n{lines}"
    from workflows.pronunciation import strip_reading_guides
    profile = assets.get_region_profile("tw")
    updated = assets.ensure_mandarin_voice(old, profile, pronunciation_mode="full")
    assert strip_reading_guides(updated).endswith(lines)
    assert "（本镜读音不念：péngyou shuō，wǒ dōu bùhǎoyìsi duōshì。）\n花花画外音：「朋友說，我都不好意思多試。」" in updated
    assert "逗号稍停" not in updated and "逐字说" not in updated
    assert updated.count(MANDARIN_VOICE) == 1 and "自然连读" in updated
    assert assets.ensure_mandarin_voice(updated, profile, pronunciation_mode="full") == updated


def test_full_pronunciation_flows_across_cuts_without_changing_the_script():
    from workflows.pronunciation import strip_reading_guides
    script = """自然亲切的台湾国语逐字说完定稿。
【逐镜分镜】
镜头 1（0–2 秒）：顾问闭唇。
花花画外音：「我看上這只高冰手鐲，」
镜头 2（2–5 秒）：抬腕。
花花同步对白：「清透又秀氣，上班戴剛好。」
镜头 3（5–6 秒）：闭唇。
无台词"""
    profile = assets.get_region_profile("tw")
    updated = assets.ensure_mandarin_voice(script, profile, pronunciation_mode="full")
    assert "（本镜读音不念：wǒ kànshàng zhèzhī gāobīng shǒuzhuó，）\n花花画外音：「我看上這只高冰手鐲，」" in updated
    assert "（本镜读音不念：qīngtòu yòu xiùqi，shàngbān dài gānghǎo。）\n花花同步对白：「清透又秀氣，上班戴剛好。」" in updated
    assert "逐字" not in updated and "第2镜" not in updated
    assert strip_reading_guides(updated).split("【逐镜分镜】")[1] == script.split("【逐镜分镜】")[1]
    assert assets.ensure_mandarin_voice(updated, profile, pronunciation_mode="full") == updated


@pytest.mark.parametrize("selected,n,seconds", [(26, 128, 26), (25, 128, 26), (26, 131, 27), (30, 128, 30)])
def test_desktop_spoken_duration_and_manual_extension(desktop, monkeypatch, selected, n, seconds):
    client, runtime, provider = desktop
    script = short_copy()
    extra = "以前逛专柜，我都不好意思多试。顾问陪我在自然光下看底子和通透。我看上这只高冰手镯，清透又秀气，上班戴刚好。每件都附鉴定证书。我真的很喜欢。"
    extra += "这只戴着很舒服。" if n == 128 else "这只戴着很舒服，很合手。"
    script["spokesperson_copy"] = extra + script["spokesperson_copy"]
    script["copywriting"] = script["guest_copy"] + script["pivot_line"] + script["spokesperson_copy"]
    assert assets._count_spoken_chars(script["copywriting"]) == n
    provider.response_factory = writer(lambda _: script)
    [(job, url)] = submit(client, pronunciation_mode="full", duration=selected, auto_duration=True)
    assert f"口播目标 {selected * 5} 个发声字" in provider.calls[0].payload["prompt"]
    assert job["status"] == "planned", job.get("error")
    assert job["duration"] == seconds
    assert job["copywriting"] == script["copywriting"]
    assert not assets.validate_shot_dialogue(job["video_prompt"], script["copywriting"])
    assert not assets.storyboard_time_issue(job["video_prompt"], seconds)
    assert "定格" not in job["video_prompt"]
    assert "shǒuzhuó" in job["video_prompt"] and job["video_prompt"].count(GUIDE) == 1
    assert not assets.speech_capacity_issue(job, seconds)
    for requested in range(25, 31):
        expected = max(requested, (n + 4) // 5)
        response = client.patch(url, json={"duration": requested, "sync_prompt": False})
        assert response.status_code == 200, response.text
        saved = response.json()["job"]
        assert saved["duration"] == expected
        assert saved["storyboard_timeline"]["speak_end_sec"] == expected
        assert not assets.storyboard_time_issue(saved["video_prompt"], expected)
        assert f"口播至{expected}.0秒" in saved["video_prompt"]
    revised = job["copywriting"].replace("这只戴着很舒服", "戴着合手")
    response = client.patch(url, json={"copywriting": revised, "sync_prompt": True, "sync_mode": "inplace"})
    assert response.status_code == 200, response.text
    saved = response.json()["job"]
    assert saved["duration"] == 30 and "口播至30.0秒" in saved["video_prompt"]
    assert not assets.validate_shot_dialogue(saved["video_prompt"], revised)
    assert provider.call_count == 2
    queued = []
    monkeypatch.setattr(runtime.scheduler, "submit_background", queued.append)
    produce = url.split("/jobs/")[0] + "/produce"
    result = client.post(produce, json={"only_job_id": job["id"], "edits": {}})
    assert result.status_code == 200, result.text
    submitted = result.json()["batch"]["jobs"][0]
    assert queued == [result.json()["run_id"]]
    assert submitted["duration"] == 30 and "口播至30.0秒" in submitted["video_prompt"]


def test_provider_prompt_places_pinyin_per_shot_and_aliases_only_mandarin_speech(tmp_path):
    from workflows.pronunciation import load_speech_aliases, prepare_prompt_for_video_provider

    # Reading notes must not rewrite spoken words.
    aliases = load_speech_aliases()
    assert "缅甸" not in aliases and "緬甸" not in aliases

    script = (
        "【口播语言】普通话。\n"
        "【读音指导，不念提示】miǎndiàn yuántóu zhí yíng，zhǐ zuò tiānrán fěicuì。shíhuājí zhūbǎo。\n"
        "setup：展厅展示缅甸天然翡翠原件。\n\n"
        "【逐镜分镜】\n\n"
        "镜头 1（0.0–5.0 秒）：展厅 @图片3 展示缅甸源头天然翡翠货盘。花花画外音，画面中无人开口。\n"
        "花花画外音：「缅甸源头直营，只做天然翡翠。」\n\n"
        "镜头 2（5.0–10.0 秒）：@图片1 花花正脸迎镜微笑。\n"
        "花花同步对白：「拾花集珠宝。」"
    )
    compiled = prepare_prompt_for_video_provider(
        script, mode="full", is_cantonese=False, expand_numbers=assets._arabic_digits_to_chinese,
    )
    # 1. Top wall-of-pinyin replaced by short header; per-shot pinyin sits right above each voice line outside quotes
    before, shots = compiled.split("【逐镜分镜】", 1)
    assert "miǎndiàn yuántóu" not in before
    assert "各镜台词正上方括号内的拼音" in before
    assert "（本镜读音不念：缅（miǎn）甸（diàn） yuántóu zhí yíng，zhǐ zuò tiānrán fěicuì。）\n花花画外音：「缅甸源头直营，只做天然翡翠。」" in shots
    assert "（本镜读音不念：shíhuājí zhūbǎo。）\n花花同步对白：「拾花集珠宝。」" in shots
    # 2. Visual descriptions & setup keep original 缅甸 (never corrupted to 缅电!)
    assert "setup：展厅展示缅甸天然翡翠原件。" in before
    assert "展示缅甸源头天然翡翠货盘" in shots
    # 3. Strictly idempotent
    assert prepare_prompt_for_video_provider(compiled, mode="full", is_cantonese=False) == compiled
    # 4. Terms mode attaches per-shot terms right above the shot
    compiled_terms = prepare_prompt_for_video_provider(script, mode="terms", is_cantonese=False)
    assert "（本镜读音不念：缅（miǎn）甸（diàn） / 翡翠读 fěicuì）\n花花画外音：「缅甸源头直营，只做天然翡翠。」" in compiled_terms
    # 5. Off mode keeps the spoken text and removes old guides.
    compiled_off = prepare_prompt_for_video_provider(script, mode="off", is_cantonese=False)
    assert GUIDE not in compiled_off and "（本镜读音不念：" not in compiled_off
    assert "花花画外音：「缅甸源头直营，只做天然翡翠。」" in compiled_off
    # 6. Cantonese strips any Mandarin pinyin guides/cues and never applies Mandarin homophone aliases
    canto_compiled = prepare_prompt_for_video_provider(compiled, mode="full", is_cantonese=True)
    assert GUIDE not in canto_compiled and "（本镜读音不念：" not in canto_compiled and "miǎndiàn" not in canto_compiled
    canto_raw = prepare_prompt_for_video_provider(script, mode="full", is_cantonese=True)
    assert GUIDE not in canto_raw and "miǎndiàn" not in canto_raw and "缅甸源头直营" in canto_raw and "缅电" not in canto_raw
    # 6b. saved_mode and custom Cantonese regions always force off
    from workflows.pronunciation import saved_mode
    assert saved_mode({"region": "香港", "pronunciation_mode": "full"}, {"pronunciation_mode": "full"}) == "off"
    assert saved_mode({"region": "香港粤语", "pronunciation_mode": "terms"}, {"pronunciation_mode": "full"}) == "off"
    assert saved_mode({}, {"regions": ["香港"], "pronunciation_mode": "full"}) == "off"
    assert assets.get_region_profile("香港粤语").id == "hk"
    assert GUIDE not in assets.ensure_mandarin_voice(compiled, assets.get_region_profile("香港粤语"), pronunciation_mode="full")
    # 7. Custom user alias file hot-reloads new words
    custom = tmp_path / "aliases.json"
    custom.write_text('{"mandarin_speech_aliases": {"缅甸": "缅电", "拿货盘": "端货盘"}}', encoding="utf-8")
    loaded = load_speech_aliases(custom)
    assert loaded["拿货盘"] == "端货盘"


@pytest.mark.parametrize("mode", ["terms", "full"])
def test_lexicon_notes_separate_syllables_and_keep_spoken_text(offline_studio, mode):
    from workflows.pronunciation import prepare_prompt_for_video_provider, strip_reading_guides

    speech = "花花画外音：「画册、圖冊、緬甸天然翡翠，畫冊、图册、缅甸。」"
    script = "【逐镜分镜】\n镜头 1（0–4 秒）：窗边。\n" + speech
    saved = assets.ensure_mandarin_voice(script, assets.get_region_profile("tw"), pronunciation_mode=mode)
    sent = prepare_prompt_for_video_provider(saved, mode=mode)
    for prompt in (saved, sent):
        assert strip_reading_guides(prompt).endswith(script)
        assert all(cue in prompt for cue in ("画（huà）册（cè）", "图（tú）册（cè）", "缅（miǎn）甸（diàn）"))
        assert all(joined not in prompt for joined in ("huàcè", "túcè", "miǎndiàn", "缅电", "緬電"))
        assert all(raw not in prompt for raw in ("huà cè", "tú cè", "miǎn diàn"))
        assert prepare_prompt_for_video_provider(prompt, mode=mode) == sent
        assert prompt.count("画（huà）册（cè）") == (1 if mode == "terms" else 2)
    assert prepare_prompt_for_video_provider(sent, mode="off").endswith(script)
    assert prepare_prompt_for_video_provider(saved, is_cantonese=True).endswith(script)


def test_local_lexicon_updates_new_and_existing_storyboards(desktop):
    from workflows.pronunciation import prepare_prompt_for_video_provider as compile_prompt
    from workflows.pronunciation_lexicon import _load, lexicon_path

    client, _, provider = desktop
    url = STUDIO + "/pronunciation-terms"
    initial = client.get(url).json()["terms"]
    assert initial == {"画册": "huà cè", "图册": "tú cè", "缅甸": "miǎn diàn"}
    script = "【逐镜分镜】\n镜头 1（0–4 秒）：窗边。\n花花画外音：「重慶的画册。」"
    saved = compile_prompt(script, mode="terms")
    for reading in ("chóngqìng", "chóng", "chóng $$$", "chóng qìng qìng", "chóngqìng qìng"):
        assert client.put(url, json={"word": "重慶", "pinyin": reading}).status_code == 422
    assert client.put(url, json={"word": "重庆"}).status_code == 422
    assert client.get(url).json()["terms"] == initial
    changed = client.put(url, json={"word": "重慶", "pinyin": "chong2 qing4"}).json()["terms"]
    assert changed["重庆"] == "chóng qìng" and lexicon_path().is_file()
    _load.cache_clear()
    assert client.get(url).json()["terms"] == changed
    for mode in ("terms", "full"):
        assert "chóngqìng" in compile_prompt(saved, mode=mode)
        assert "重（chóng）" not in compile_prompt(saved, mode=mode)
    assert "重庆读 chóngqìng" in assets.ensure_mandarin_voice(script, assets.get_region_profile("sg"))
    client.put(url, json={"word": "重庆", "pinyin": "zhòng qìng"})
    assert "重庆读 zhòngqìng" in compile_prompt(saved, mode="terms")
    assert client.put(url, json={"word": "重慶", "pinyin": None}).json()["terms"] == initial
    assert compile_prompt(saved, mode="terms") == saved
    assert provider.call_count == 0


def test_old_prompt_uses_current_notes_even_without_shot_headings(offline_studio):
    from workflows.pronunciation import prepare_prompt_for_video_provider

    prompt = "【读音指导，不念提示】miǎndiàn huàcè túcè\n画面为展厅。"
    sent = prepare_prompt_for_video_provider(prompt, mode="full", spoken_copy="緬甸畫冊、圖冊。")
    assert "缅（miǎn）甸（diàn） 画（huà）册（cè）、图（tú）册（cè）。" in sent and sent.endswith("画面为展厅。")
    assert prepare_prompt_for_video_provider(sent, mode="off") == "画面为展厅。"

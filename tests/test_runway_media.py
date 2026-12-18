import asyncio
import re
import subprocess
from pathlib import Path

import pytest

from transports.media_pool import MediaProcessPool, resolve_media_binary
from workflows.runway_media import _dimensions, _titles, finish
from workflows.runway_template import COVER_VERSE, LOOKS, VERSES, beat_frames, issue_labels, runway_prompt, verse_styles
from workflows.runway_timing import _align, _scores, planned


def _ffmpeg(*args: str | Path) -> bytes:
    return subprocess.run(
        [resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", *args],
        capture_output=True, check=True, timeout=90,
    ).stdout


@pytest.fixture(scope="module")
def take(tmp_path_factory):
    folder = tmp_path_factory.mktemp("合片 '单条'")
    movie, bgm = folder / "动态片源.mp4", folder / "测试噪声.wav"
    # Frame 599 is dark grey. The white flash beginning at frame 600 must never appear.
    _ffmpeg(
        "-f", "lavfi", "-i", "color=gray:size=90x160:rate=24:duration=26",
        "-f", "lavfi", "-i", "anullsrc=r=32000:cl=mono:d=26",
        "-vf", "drawbox=color=0x444444:t=fill:enable='gte(n,599)',drawbox=color=white:t=fill:enable='gte(n,600)'",
        "-c:v", "libx264", "-c:a", "aac", movie,
    )
    _ffmpeg("-f", "lavfi", "-i", "anoisesrc=r=32000:a=0.25:d=26.08:seed=23", bgm)
    return movie, bgm


def _sample(path, seconds):
    return _ffmpeg(
        "-ss", str(seconds), "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    )


@pytest.mark.parametrize("titles", [True, False])
def test_finish_single_take_freezes_on_beat_and_replaces_source_audio(take, tmp_path, titles):
    movie, bgm = take
    output = tmp_path / "新目录" / "成片.mp4"
    order = [5, 6, 2]
    assert finish(movie, output, bgm=bgm, titles=titles, order=order) == output
    report = asyncio.run(MediaProcessPool().gate_check(output))
    assert report["passed"], report
    meta = report["probe"]
    assert (meta["width"], meta["height"], meta["fps"], meta["video_frames"]) == (480, 854, 24, 624)
    assert meta["video_duration_sec"] == meta["audio_duration_sec"] == 26
    tail = _sample(output, 25.00)
    assert 62 <= tail[len(tail) // 2] <= 74
    assert 62 <= _sample(output, 25.95)[len(tail) // 2] <= 74
    settling = _sample(output, 24.75)
    assert 120 <= settling[len(settling) // 2] <= 136
    assert (max(tail) - min(tail) > 15) is titles
    assert not list(output.parent.glob(".runway-*"))


def _events(order, **kwargs):
    for line in _titles(order, **kwargs).splitlines():
        if line.startswith("Dialogue:"):
            fields = line.split(",", 9)
            start, end = (float(stamp.split(":")[-1]) for stamp in fields[1:3])
            yield fields[4], start, end, fields[9]


@pytest.mark.parametrize("order", [[5, 6, 4, 8, 2, 3, 7, 1][:size] for size in range(1, 9)])
def test_type_follows_selection_and_beat_windows(order):
    labels = ("晴水青碧", "红翡朱砂", "白冰月白", "墨翠墨韵", "紫罗兰紫云", "天空蓝浅青", "黄翡杏黄", "帝王绿绿织")
    events = list(_events(order))
    for look, first, stop in planned(order, 26):
        for frame in range(first, stop):
            active = [(role, text) for role, a, b, text in events if round(a*24) <= frame < round(b*24)]
            if look == 0:
                assert all(role in ("lotus", "seal") for role, _ in active)
                continue
            words = "".join(t.split("}")[-1] for role, t in active if role in ("jade", "dress"))
            if (first == 0 and frame >= 43) or frame >= 571:
                assert not words
            else:
                assert words == labels[look-1]
            for role, text in active:
                if role == "issue":
                    number = order.index(look) + 1
                    expected = "LOOK " + issue_labels(0)[number-1]
                    assert re.sub(r"\{[^}]*}", "", text).replace(r"\N", " ") == expected


def test_printed_issue_numbers_match_the_slot_in_both_modes():
    order = [4, 3, 1, 5, 2, 6, 7, 8]
    forms = list(zip("01 02 03 04 05 06 07 08".split(), "ONE TWO THREE FOUR FIVE SIX SEVEN EIGHT".split(),
                     "一二三四五六七八", "壹贰叁肆伍陆柒捌", strict=True))
    variations = set()
    for seed in range(24):
        events = _events(order, verse_seed=seed)
        issues = [re.sub(r"\{[^}]*}", "", text).replace(r"\N", " ") for role, _, _, text in events if role == "issue"]
        prompt = runway_prompt(order, model_titles=True, verse_seed=seed)
        assert re.findall("编号「([^」]+)」", prompt) == issues
        for issue, choices in zip(issues, forms, strict=True):
            assert issue.startswith("LOOK ") and issue[5:] in choices
        variations.add(issues[4])
        assert issues[3] == "LOOK 肆"
    assert len(variations) >= 3


@pytest.mark.parametrize(("width", "height"), [(480, 854), (854, 480), (1080, 1080)])
def test_editorial_folios_change_scale_and_layout_by_slot(width, height):
    order = [6, 2, 1, 7, 3, 5, 4, 8]
    events = list(_events(order, width=width, height=height))
    folios = [(a, b, t) for role, a, b, t in events if role == "issue"]
    assert len(folios) == len(order)
    positions = []
    figures = []
    for i, (a, b, t) in enumerate(folios):
        assert round(a * 24) == beat_frames(8)[i]
        prefix = r"LOOK\N" if i in (0, 3, 7) else "LOOK "
        expected = prefix + ("01", "02", "三", "肆", "伍", "SIX", "07", "捌")[i]
        assert re.sub(r"\{[^}]*}", "", t) == expected
        if i == 3:
            assert r"\an8" in t and t.count(r"\fn") == 2
        assert re.search(r"\\fn(Didot|Bodoni MT|Liberation Serif)\\fsp[1-9]", t)
        caps, number = map(int, re.findall(r"\\fs(\d+)", t))
        assert number > caps >= (52 if i == 3 else 66)
        positions.append(re.search(r"\\pos\((\d+,\d+)\)", t)[1])
        figures.append(number)
    assert len(set(positions)) >= 4
    assert len(set(figures)) >= 5 and figures[6] == max(figures)
    assert 1 < folios[-1][1] - folios[-1][0] < 1.4
    assert sum(role == "corner" for role, *_ in events) == 4
    assert all(b <= 1.8 for role, _, b, _ in events if role == "corner")


@pytest.mark.parametrize(("width", "height"), [(480, 854), (854, 480), (1080, 1080)])
def test_verse_faces_and_sizes_follow_jade_without_replacement(width, height):
    order = [4, 3, 1, 5, 2, 6, 7, 8]
    for seed in range(16):
        styles = verse_styles(seed)
        assert len({s.family for s in styles.values()}) == len({s.size for s in styles.values()}) == 8
        order = order[1:] + order[:1]
        seen = set()
        for role, a, _, text in _events(order, width=width, height=height, verse_seed=seed):
            if role != "verse":
                continue
            look = next(i for i, start, end in planned(order, 26) if start <= round(a*24) < end)
            seen.add(look)
            style = styles[look]
            assert rf"\fn{style.family}\b400" in text and rf"\fs{style.size}" in text
            x, y = map(int, re.search(r"\\pos\((\d+),(\d+)\)", text).groups())
            margin = style.size / 2
            assert margin < x < width * 1080 / min(width, height) - margin
            assert margin < y < height * 1080 / min(width, height) - margin
        assert seen == set(order)
    assert verse_styles(1) != verse_styles(2)
    assert runway_prompt(order, verse_seed=1) == runway_prompt(order, verse_seed=2)


def test_original_cover_interlude_and_clean_plates():
    events = list(_events(list(range(1, 9))))

    def at(seconds):
        return [(role, text) for role, start, end, text in events if start <= seconds < end]

    def words(seconds, kind):
        return "".join(text.split("}")[-1] for role, text in at(seconds) if role == kind)

    assert words(0, "brand") == words(25.99, "brand") == "拾花集珠宝"
    assert words(0, "masthead") == "「东方霓裳」"
    assert words(0, "verse") == "罗衣何飘飘" and words(0, "footer") == "BEYOND ORDINARY"
    assert all(r"\fn" in t and r"\b400" in t and r"\bord" not in t for k, _, _, t in events if k == "verse")
    assert words(0, "jade") == words(1.1, "jade") == "晴水"
    big = [text for role, text in at(0) if role == "jade"]
    assert all(r"\b900" in t for t in big)
    assert int(re.search(r"\\pos\((\d+)", big[0])[1]) < 540 < int(re.search(r"\\pos\((\d+)", big[1])[1])
    assert words(1.9, "masthead") == "「东方霓裳」"
    assert words(1.9, "verse") == "罗衣何飘飘" and not words(1.9, "jade")
    assert all(role != "brand-frame" for role, _ in at(1.9))
    assert words(1.9, "brand") == "拾花集珠宝"
    assert not at(2.0)
    assert words(5.5, "verse") == "红袖添香"
    assert words(15, "verse") == "紫绡凝露"
    assert not at(11.6) and not at(12.49)
    assert {role for role, _ in at(12.5)} == {"seal", "lotus"}
    assert words(12.5, "seal").endswith("东方霓裳")
    assert all(role not in ("seal", "lotus") for role, _ in at(13.1))
    assert words(11, "jade") == "墨翠"
    assert words(19.5, "jade") == words(21.19, "jade") == "黄翡"
    assert words(21.20, "jade") == words(22.69, "jade") == "帝王绿"
    assert not at(23.80) and not at(24.69)
    assert {role for role, _ in at(24.70)} == {"brand", "lotus"}


def test_shot_colours_override_planned_beats_including_delayed_interlude():
    order = [6, 2, 1, 7, 3, 5, 4, 8]
    cuts = [0, 77, 149, 267, 301, 356, 421, 461, 520, 624]
    expected = list(zip([6, 2, 1, 7, 0, 3, 5, 4, 8], cuts[:-1], cuts[1:], strict=True))
    colours = [(36, 93, 165), (184, 8, 23), (18, 150, 135), (224, 178, 67), None,
               (221, 218, 218), (139, 35, 191), (28, 27, 28), (17, 132, 47)]
    samples = []
    for (_, start, end), colour in zip(expected, colours, strict=True):
        rgb = bytes(colour)*768 if colour else bytes((220, 170, 44))*384 + bytes([140])*1152
        samples.extend([_scores(rgb, False)]*(end-start))
    cues = _align(planned(order, 26), samples)
    assert cues == expected
    labels = list(_events(order, cues=cues))
    for frame, name in [(266, "晴水"), (267, "黄翡"), (301, ""), (355, ""), (356, "白冰"),
                        (420, "白冰"), (421, "紫罗兰"), (519, "墨翠"), (520, "帝王绿")]:
        assert "".join(t.split("}")[-1] for k, a, b, t in labels if k == "jade" and a <= frame/24 < b) == name


@pytest.mark.parametrize("order", [[], [1, 1], [True], [999], [0]])
def test_invalid_order_guard(tmp_path, order):
    with pytest.raises(ValueError, match="造型"):
        finish(tmp_path / "unused", tmp_path / "old.mp4", bgm=tmp_path / "none", titles=True, order=order)


def test_short_audio_and_conflicting_output_keep_previous_files(take, tmp_path):
    movie, bgm = take
    output = tmp_path / "previous.mp4"
    output.write_bytes(b"previous")
    short = tmp_path / "short.wav"
    _ffmpeg("-f", "lavfi", "-i", "anoisesrc=d=2:seed=5", short)
    with pytest.raises(ValueError, match="时长不足"):
        finish(movie, output, bgm=short, titles=False, order=[1])
    # The take contains 26 seconds of silence. Failed post-encode checks must also stay atomic.
    with pytest.raises(ValueError, match="成片音画检查失败"):
        finish(movie, output, bgm=movie, titles=False, order=[1])
    assert output.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".runway-*"))
    with pytest.raises(ValueError, match="独立"):
        finish(movie, movie, bgm=bgm, titles=True, order=[2])


@pytest.mark.parametrize(
    ("ratio", "resolution", "expected"),
    [
        ("9:16", "480p", (480, 854)), ("16:9", "480P", (854, 480)), ("21:9", "720P", (1680, 720)),
        ("4:3", "1080p", (1440, 1080)), ("3:4", "720p", (720, 960)), ("1:1", "1080P", (1080, 1080)),
        ("16:9", "4K", (3840, 2160)), ("9:16", "4k", (2160, 3840)),
    ],
)
def test_lettering_uses_output_geometry(ratio, resolution, expected):
    w, h = _dimensions(ratio, resolution, {})
    assert (w, h) == expected
    script = _titles([1, 2, 3, 4, 5, 6, 7, 8], duration=26, width=w, height=h)
    pw, ph = map(int, re.findall(r"PlayRes[XY]: (\d+)", script))
    assert pw/ph == pytest.approx(w/h, abs=0.001)
    for x, y in re.findall(r"\\pos\((\d+),(\d+)\)", script):
        assert 0 < int(x) < pw and 0 < int(y) < ph


def test_adaptive_uses_rotated_display_aspect_ratio():
    stream = {"width": 720, "height": 480, "display_aspect_ratio": "16:9"}
    assert _dimensions("adaptive", "720P", stream) == (1280, 720)
    assert _dimensions("adaptive", "720P", dict(stream, side_data_list=[{"rotation": -90}])) == (720, 1280)


@pytest.mark.parametrize("duration", [2, 3, 4, 12, 13, 15, 25, 27, 30, 45])
def test_non_default_title_windows_match_the_selected_time(duration):
    for order in ([4], [6, 1], [1, 8, 5, 4, 2, 3, 7, 6], [7, 8, 2, 1, 5, 3, 6, 4]):
        cuts = beat_frames(len(order), duration)
        slots = set()
        split, resume, end_titles = (round(t * 24 * duration / 26) for t in (11.6, 13.1, 23.8))
        for role, start, end, _ in _events(order, duration=duration, width=1920, height=1080):
            a, b = round(start*24), round(end*24)
            assert 0 <= a < b <= duration*24
            if a < resume and b > split:
                assert role in ("lotus", "seal") and b == resume
            if b > end_titles:
                assert role in ("lotus", "brand") and a == round(24.7 * 24 * duration / 26)
            if role in ("jade", "dress"):
                slot = next(i for i in range(len(order)) if cuts[i] <= a < b <= cuts[i+1])
                slots.add(slot)
        assert slots == set(range(len(order)))


@pytest.mark.parametrize(
    ("duration", "ratio", "resolution", "size"),
    [(2, "16:9", "720P", (1280, 720)), (15, "adaptive", "480P", (854, 480)), (45, "1:1", "480p", (480, 480))],
)
def test_finish_custom_length_music_and_layout(take, tmp_path, duration, ratio, resolution, size):
    _, bgm = take
    source, output = tmp_path / "横拍.mp4", tmp_path / "成片.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", f"color=gray:size=160x90:rate=30:duration={duration}",
        "-c:v", "libx264", source,
    )
    finish(source, output, bgm=bgm, titles=True, order=list(range(1, 9)),
           duration=duration, ratio=ratio, resolution=resolution)
    result = asyncio.run(MediaProcessPool().gate_check(output))
    assert result["passed"], result
    meta = result["probe"]
    assert (meta["width"], meta["height"]) == size
    assert meta["video_duration_sec"] == meta["audio_duration_sec"] == duration
    assert meta["video_frames"] == duration * 24


@pytest.mark.parametrize("opts", [{"duration": 46}, {"duration": 0}, {"ratio": "3:1"}, {"resolution": "5K"}])
def test_invalid_export_options_rejected_before_opening_media(tmp_path, opts):
    with pytest.raises(ValueError, match=r"画幅|时长"):
        finish(tmp_path / "unused", tmp_path / "old.mp4", bgm=tmp_path / "none", titles=True, order=[1], **opts)


@pytest.mark.parametrize(("duration", "drift"), [(2, -0.06), (26, 0), (45, 0.19)])
def test_original_audio_only_preserves_model_track(tmp_path, duration, drift):
    # Independent noise with a silent gap makes accidental soundtrack substitution observable.
    source, output = tmp_path / "原声.mp4", tmp_path / "导出.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", f"color=gray:size=160x90:rate=24:duration={duration}",
        "-f", "lavfi", "-i", f"anoisesrc=r=32000:a=0.12:d={duration+drift}:seed=9",
        "-af", "volume=0:enable='between(t,0.35,0.85)'", "-c:v", "libx264", "-c:a", "aac", source,
    )
    finish(source, output, bgm=None, titles=True, order=list(range(1, 9)),
           duration=duration, ratio="16:9", resolution="480p")
    result = asyncio.run(MediaProcessPool().gate_check(output))
    assert result["passed"], result
    meta = result["probe"]
    assert (meta["width"], meta["height"], meta["video_frames"]) == (854, 480, duration * 24)
    assert abs(meta["audio_duration_sec"] - duration) < 0.025
    gap = _ffmpeg("-i", output, "-ss", "0.50", "-t", "0.15", "-f", "s16le", "-")
    assert gap and not any(gap)
    assert any(_ffmpeg("-i", output, "-ss", "1.2", "-t", "0.15", "-f", "s16le", "-"))


def test_missing_original_sound_does_not_fall_back_to_bgm(take, tmp_path):
    silent, _ = take
    source, output = tmp_path / "无声轨.mp4", tmp_path / "上次成片.mp4"
    output.write_bytes(b"previous")
    _ffmpeg("-i", silent, "-c:v", "copy", "-an", source)
    with pytest.raises(ValueError, match="没有原声音轨"):
        finish(source, output, bgm=None, titles=False, order=[1])
    with pytest.raises(ValueError, match="原声音轨为空或静音"):
        finish(silent, output, bgm=None, titles=False, order=[1])
    assert output.read_bytes() == b"previous"
    assert not list(tmp_path.glob(".runway-*"))

@pytest.mark.parametrize("first", range(1, 9))
def test_every_inside_page_has_matching_verse_in_both_modes(first):
    order = list(range(first, 9)) + list(range(1, first))
    prompt = runway_prompt(order, model_titles=True)
    assert "双线切角" not in prompt and "金莲花" in prompt
    assert "Didot" in prompt and "细灰四角框" in prompt and "清秀行楷" in prompt
    assert COVER_VERSE in prompt
    groups = prompt.split("｜LOOK ")[1:]
    events = list(_events(order))
    for i, (look_id, group) in enumerate(zip(order, groups, strict=True)):
        expected = VERSES[LOOKS[look_id-1].jade] if i else COVER_VERSE
        folio = f"LOOK {issue_labels(0)[i]}"
        assert f"编号「{folio}」" in group
        style = verse_styles(0)[look_id]
        assert f"竖诗用{style.label}，字号{style.size}。" in group
        if i:
            assert f"另一侧竖排「{expected}」" in group
        t = beat_frames(8)[i] / 24
        assert "".join(text.split("}")[-1] for k, a, b, text in events if k == "verse" and a <= t < b) == expected


def test_deep_jade_with_gold_embroidery_does_not_extend_yellow():
    # Dark green under the blue lights, alternating with gold and plain silk.
    pixels = bytes([12, 68, 48, 209, 159, 64, 12, 68, 48]) * (24 * 32 // 3)
    votes = _scores(pixels, wide=False)
    assert votes[8] > votes[7] > votes[1]
    light = _scores(bytes([23, 112, 103]) * (24 * 32), wide=False)
    assert light[1] > light[8]

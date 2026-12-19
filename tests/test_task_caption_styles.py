"""Check the desktop caption controls on rendered frames and editable ASS sidecars."""

import pytest

from tests.test_task_audio_edit import edit, ff, stream_hash
from transports.base import NonRetryableTransportError
from transports.media_pool import MediaProcessPool

_WIDTH, _HEIGHT = 384, 640


@pytest.fixture(scope="module")
def black_movie(tmp_path_factory):
    src = tmp_path_factory.mktemp("字幕样式") / "黑底.mp4"
    ff("-f", "lavfi", "-i", f"color=black:s={_WIDTH}x{_HEIGHT}:r=24:d=1",
       "-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.02:d=1:seed=23",
       "-c:v", "libx264", "-c:a", "aac", src)
    return src


def _styles(ass):
    return [line.split(",") for line in ass.splitlines() if line.startswith("Style: ")]


def _pixels(movie, y):
    data = ff("-ss", "0.50", "-i", movie, "-vf", f"crop={_WIDTH}:96:0:{y-48}",
              "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-")
    return list(zip(data[::3], data[1::3], data[2::3], strict=True))


async def test_bilingual_fill_outline_and_half_opacity_box_render_together(black_movie, tmp_path):
    out = tmp_path / "双色字幕.mp4"
    await edit("burn_styled_subtitles", black_movie, out, text="翡翠 SALE", secondary_lines=["JADE"],
               font_family="苹方", font_size=24, en_font_size=20, preset_style="jianying_9x16",
               zh_y_pos=288, en_y_pos=-288, subtitle_color="#FF0000", outline_color="#00ff00",
               outline_width=4, background_color="#0000FF", background_opacity=0.5)
    styles = _styles(out.with_suffix(".ass").read_text(encoding="utf-8"))
    assert styles[0][1:3] == ["PingFang SC", "45"]
    assert styles[1][2] == "34"
    for style in styles:
        assert style[3:7] == ["&H000000FF", "&H000000FF", "&H0000FF00", "&H80FF0000"]
        assert style[15:18] == ["4", "4", "8"]
    for y in (224, 416):
        pixels = _pixels(out, y)
        assert sum(r > 155 and g < 95 and b < 95 for r, g, b in pixels) > 25
        assert sum(g > 155 and r < 95 and b < 95 for r, g, b in pixels) > 100
        assert sum(105 < b < 150 and r < 40 and g < 40 for r, g, b in pixels) > 250
    assert max(max(rgb) for rgb in _pixels(out, 90)) < 10
    assert stream_hash(out, "a") == stream_hash(black_movie, "a")


async def test_zero_width_and_transparent_box_only_draw_text(black_movie, tmp_path):
    out = tmp_path / "无描边.mp4"
    await edit("burn_styled_subtitles", black_movie, out, text="JADE", font_family="宋体",
               preset_style="jianying_9x16", zh_y_pos=0, subtitle_color="#ff0000",
               outline_color="#00ff00", outline_width=0, background_color="#0000ff", background_opacity=0)
    [style] = _styles(out.with_suffix(".ass").read_text(encoding="utf-8"))
    assert style[1] == "Songti SC"
    assert style[15:18] == ["1", "0", "0"]
    pixels = _pixels(out, 320)
    assert sum(r > 160 for r, g, b in pixels) > 20
    assert not any(g > 125 or b > 125 for r, g, b in pixels)


async def test_legacy_opaque_box_with_no_outline(black_movie, tmp_path):
    out = tmp_path / "纯色背景.mp4"
    await edit("burn_styled_subtitles", black_movie, out, text="JADE", font_family="楷体", font_size=80,
               margin_v=640, subtitle_color="#ff0000", outline_color="#00ff00", outline_width=0,
               background_color="#0000ff", background_opacity=1)
    [style] = _styles(out.with_suffix(".ass").read_text(encoding="utf-8"))
    assert style[1] == "Kaiti SC"
    assert style[6] == "&H00FF0000" and style[15:18] == ["4", "0", "4"]
    pixels = _pixels(out, 300)
    assert sum(r > 160 for r, g, b in pixels) > 20
    assert sum(b > 195 for r, g, b in pixels) > 250
    assert not any(g > 125 for r, g, b in pixels)


@pytest.mark.parametrize(("preset", "back", "zh", "en"),
                         [("legacy", "&H90000000", "3", "2"), ("jianying_9x16", "&H64000000", "4.5", "3.5")])
def test_omitted_options_preserve_existing_caption_defaults(preset, back, zh, en):
    ass = MediaProcessPool._build_ass_from_copywriting(
        "原有字幕", 2, preset_style=preset, play_res_x=1080, play_res_y=1920, secondary_lines=["Hello"])
    for style, width in zip(_styles(ass), [zh, en], strict=True):
        assert style[3:7] == ["&H00FFFFFF", "&H00FFFFFF", "&H00000000", back]
        assert style[15:18] == ["1", width, "0"]


@pytest.mark.parametrize("options", [
    {"subtitle_color": "#FF0000\nStyle: forged"}, {"outline_color": "ABCDEF"}, {"background_color": "#fff"},
    {"outline_width": -1}, {"outline_width": 9}, {"outline_width": True}, {"outline_width": float("nan")},
    {"background_opacity": -0.1}, {"background_opacity": 1.1}, {"background_opacity": float("inf")},
])
def test_invalid_caption_options_are_rejected(options):
    with pytest.raises(NonRetryableTransportError):
        MediaProcessPool._build_ass_from_copywriting("字幕", 1.0, **options)


async def test_bundled_jianying_fonts_render_distinct_chinese_glyphs(black_movie, tmp_path):
    from server.studio_api import PostEditJobReq

    rendered = {}
    for label, expected_family in [
        ("黑体", None),
        ("新青年体", "文悦新青年体 (非商用) W8"),
        ("大黑简繁", "励字大黑简繁"),
    ]:
        req = PostEditJobReq(operation="add_subtitles", font_family=label)
        assert req.font_family == label
        out = tmp_path / f"{label}.mp4"
        await edit(
            "burn_styled_subtitles", black_movie, out, text="新青年大黑翡翠",
            font_family=label, font_size=18, preset_style="jianying_9x16",
            zh_y_pos=0, subtitle_color="#FFFFFF", outline_width=0, background_opacity=0,
        )
        [style] = _styles(out.with_suffix(".ass").read_text(encoding="utf-8"))
        if expected_family is not None:
            assert style[1] == expected_family
        pixels = _pixels(out, 320)
        assert sum(r > 180 and g > 180 and b > 180 for r, g, b in pixels) > 50
        rendered[label] = pixels

    assert rendered["新青年体"] != rendered["黑体"]
    assert rendered["大黑简繁"] != rendered["黑体"]
    assert rendered["新青年体"] != rendered["大黑简繁"]

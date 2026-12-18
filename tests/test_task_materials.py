"""Local FFmpeg tests for timeline materials, checked against decoded video and noise."""

import pytest

from tests.test_task_audio_edit import _correlation, _samples, edit, ff, rms, stream_hash
from transports.base import NonRetryableTransportError


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("剪辑素材")
    # The original changes shade at frame 18. The inserted clip has its own
    # cut and a different frame rate, resolution, and independent noise pattern.
    for name, size, rate, length, cut, first, last, seed in [
        ("原片", "64x96", 24, 2, 0.75, "0x404040", "0x808080", 37),
        ("素材", "96x144", 30, 1, 0.5, "white", "0xC0C0C0", 46),
    ]:
        picture = (f"color=c={first}:s={size}:r={rate}:d={length},"
                   f"drawbox=x=0:y=0:w=iw:h=ih:c={last}:t=fill:enable='gte(t,{cut})'")
        ff("-f", "lavfi", "-i", picture,
           "-f", "lavfi", "-i", f"anoisesrc=r=48000:a=0.08:d={length}:seed={seed}",
           "-c:v", "libx264", "-c:a", "aac", folder / f"{name}.mp4")
    ff("-i", folder / "原片.mp4", "-c:v", "copy", "-an", folder / "静音.mp4")
    ff("-f", "lavfi", "-i", "color=c=black:s=64x96:r=30000/1001:d=2", "-c:v", "libx264", folder / "分数帧.mp4")
    ff("-f", "lavfi", "-i", "anoisesrc=r=48000:a=0.08:d=1:seed=15", folder / "叠音.wav")
    ff("-f", "lavfi", "-i", "color=c=white:s=64x96", "-frames:v", "1", folder / "静帧.png")
    ff("-f", "lavfi", "-i", "nullsrc=s=64x96:r=1:d=1,format=rgba,"
       "geq=r=255:g=255:b=255:a='if(lt(X,W/2),0,255)'", "-frames:v", "1", folder / "透明.png")
    return folder


async def _add(source, out, asset, kind, mode, *, start=0.75, duration=0.5, **options):
    return await edit("add_material", source, out, material_path=str(asset), material_kind=kind,
                      material_mode=mode, start_sec=start, material_duration=duration, **options)


def _frames(out, probe, count):
    assert (probe["width"], probe["height"], probe["fps"], probe["video_frames"]) == (64, 96, 24, count)
    assert probe["video_duration_sec"] == pytest.approx(count / 24, abs=0.001)
    if probe["has_audio"]:
        assert probe["audio_duration_sec"] == pytest.approx(count / 24, abs=0.025)
    raw = ff("-i", out, "-pix_fmt", "gray", "-f", "rawvideo", "-")
    area = 64 * 96
    assert len(raw) == area * count
    return [raw[n:n + area] for n in range(0, len(raw), area)]


@pytest.mark.parametrize(("name", "kind", "offset", "level"), [
    ("素材.mp4", "video", 0.5, 192),
    ("静帧.png", "image", 0, 255),
])
async def test_cover_only_changes_requested_frames_and_keeps_original_sound(media, tmp_path, name, kind, offset, level):
    src, out = media / "原片.mp4", tmp_path / "覆盖.mp4"
    probe = await _add(src, out, media / name, kind, "cover", start=0.5, material_in_sec=offset)
    frames = _frames(out, probe, 48)
    assert stream_hash(out, "a") == stream_hash(src, "a")
    for i, frame in enumerate(frames):
        target = 64 if i < 12 else level if i < 24 else 128
        assert (min(frame), max(frame)) == pytest.approx((target, target), abs=6), i


async def test_scaled_transparent_image_leaves_picture_visible_around_and_through_it(media, tmp_path):
    out = tmp_path / "角标.mp4"
    probe = await _add(media / "静音.mp4", out, media / "透明.png", "image", "cover", material_scale=0.5)
    frames = _frames(out, probe, 48)
    assert not probe["has_audio"]
    # The layer fills x=16..47 and y=24..71, with its left half transparent.
    for i, frame in enumerate(frames):
        for x, y in [(8, 48), (24, 48), (40, 48), (56, 48), (40, 16), (40, 80)]:
            expected = 255 if 18 <= i < 30 and (x, y) == (40, 48) else (64 if i < 18 else 128)
            assert frame[64 * y + x] == pytest.approx(expected, abs=6), (i, x, y)


@pytest.mark.parametrize(("mode", "at", "count"), [("cover", 37, 60), ("cover", 59, 60), ("insert", 37, 61)])
async def test_single_frame_at_fractional_rate_has_no_neighbouring_frame_changes(media, tmp_path, mode, at, count):
    out = tmp_path / "单帧.mp4"
    tick = 1001 / 30000
    probe = await _add(media / "分数帧.mp4", out, media / "静帧.png", "image", mode, start=at*tick, duration=tick)
    assert (probe["fps"], probe["video_frames"], probe["has_audio"]) == (29.97, count, False)
    raw = ff("-i", out, "-pix_fmt", "gray", "-f", "rawvideo", "-")
    assert [i for i, value in enumerate(raw[::64*96]) if value > 180] == [at]


@pytest.mark.parametrize(("kind", "mode"), [("image", "cover"), ("video", "insert")])
@pytest.mark.parametrize("zoom", [1, 2, 4, 10])
async def test_material_zoom_retains_center_and_canvas(media, tmp_path, kind, mode, zoom):
    # The initial full-frame crop of this landscape material is the central 320x480.
    pattern = "color=black:s=640x480:r=24:d=1,drawbox=x=310:y=220:w=20:h=40:c=white:t=fill"
    asset = tmp_path / ("定位.png" if kind == "image" else "定位.mp4")
    ff("-f", "lavfi", "-i", pattern, *(["-frames:v", "1"] if kind == "image" else ["-c:v", "libx264"]), asset)
    out = tmp_path / "放大.mp4"
    probe = await _add(media / "原片.mp4", out, asset, kind, mode, material_scale=zoom)
    frames = _frames(out, probe, 48 if mode == "cover" else 60)
    for i in (18, 29):
        # Measure along the axes to avoid the anti-aliased corners.
        xs = [x for x in range(64) if frames[i][48*64 + x] > 127]
        ys = [y for y in range(96) if frames[i][y*64 + 32] > 127]
        bounds = (xs[0], ys[0], xs[-1] + 1, ys[-1] + 1)
        assert bounds == pytest.approx((32-2*zoom, 48-4*zoom, 32+2*zoom, 48+4*zoom), abs=1)
    assert max(frames[17]) < 100 and max(frames[30]) < 150


@pytest.mark.parametrize(("scale", "width", "height"), [(0.1, 6, 4), (0.5, 32, 16)])
async def test_small_insert_centers_complete_landscape_on_black(media, tmp_path, scale, width, height):
    asset, out = tmp_path / "宽图.png", tmp_path / "缩小.mp4"
    ff("-f", "lavfi", "-i", "color=white:s=128x64", "-frames:v", "1", asset)
    probe = await _add(media / "原片.mp4", out, asset, "image", "insert", material_scale=scale)
    frames = _frames(out, probe, 60)
    for frame in frames[18:30]:
        xs = [x for x in range(64) if frame[48*64+x] > 127]
        ys = [y for y in range(96) if frame[y*64+32] > 127]
        assert (len(xs), len(ys)) == (width, height)
        assert (xs[0], ys[0]) == pytest.approx(((64-width)/2, (96-height)/2), abs=1)
        assert max(frame[:64] + frame[-64:]) < 10


@pytest.mark.parametrize("sound", [False, True])
async def test_insert_shifts_later_picture_and_sound_together(media, tmp_path, sound):
    src, clip, out = media / "原片.mp4", media / "素材.mp4", tmp_path / "中间插入.mp4"
    probe = await _add(src, out, clip, "video", "insert", material_sound=sound, material_in_sec=0.25)
    frames = _frames(out, probe, 60)
    assert [f[0] for f in frames] == pytest.approx([64]*18 + [255]*6 + [192]*6 + [128]*30, abs=6)
    actual, original = _samples(out), _samples(src)
    assert _correlation(actual, original, 0.05, 0.7) > 0.75
    assert _correlation(actual, original, 1.30, 2.45, offset=-0.5) > 0.75
    if sound:
        assert _correlation(actual, _samples(clip), 0.80, 1.20, offset=-0.5) > 0.75
    else:
        assert rms(out, 0.80, 0.40) < 5


@pytest.mark.parametrize("at", [0, 2])
async def test_image_can_be_inserted_before_or_after_the_entire_take(media, tmp_path, at):
    src, out = media / "原片.mp4", tmp_path / "插图.mp4"
    probe = await _add(src, out, media / "静帧.png", "image", "insert", start=at)
    frames = _frames(out, probe, 60)
    expected = [64]*18 + [128]*30
    expected[at*24:at*24] = [255]*12
    assert [frame[0] for frame in frames] == pytest.approx(expected, abs=6)
    assert rms(out, at + 0.05, 0.4) < 5
    delay = 0 if at else 0.5
    assert _correlation(_samples(out), _samples(src), delay + 0.05, delay + 1.95, -delay) > 0.75


async def test_short_insert_holds_final_frame_and_pads_audio_with_silence(media, tmp_path):
    out = tmp_path / "短素材.mp4"
    probe = await _add(media / "静音.mp4", out, media / "素材.mp4", "video", "insert",
                       material_in_sec=0.75, material_sound=True)
    frames = _frames(out, probe, 60)
    assert [frame[0] for frame in frames[18:30]] == pytest.approx([192]*12, abs=6)
    assert rms(out, 0.1, 0.5) < 5
    assert rms(out, 0.8, 0.15) > 300
    assert rms(out, 1.05, 1.3) < 5


async def test_mix_keeps_picture_and_adjusts_only_added_track(media, tmp_path):
    src, clip = media / "原片.mp4", media / "叠音.wav"
    original, added = _samples(src), _samples(clip)
    levels = []
    for gain in (0, -6):
        out = tmp_path / f"混合{gain}.mp4"
        probe = await _add(src, out, clip, "audio", "mix", material_in_sec=0.25, material_gain_db=gain)
        assert stream_hash(src, "v") == stream_hash(out, "v")
        assert probe["audio_duration_sec"] == pytest.approx(2, abs=0.025)
        actual = _samples(out)
        for begin, end in ((0.05, 0.70), (1.30, 1.95)):
            assert _correlation(actual, original, begin, end) > 0.75
        assert _correlation(actual, original, 0.80, 1.20) > 0.5
        assert _correlation(actual, added, 0.80, 1.20, offset=-0.5) > 0.25
        # Project onto the inserted noise pattern to isolate its level in the mix.
        samples = range(round(0.8 * 48000), round(1.2 * 48000))
        levels.append(sum(actual[i] * added[i - 48000 // 2] for i in samples))
    assert levels[1] / levels[0] == pytest.approx(10 ** (-6 / 20), rel=0.12)


async def test_mix_can_silence_entire_original_soundtrack(media, tmp_path):
    out, track = tmp_path / "仅素材音.mp4", media / "叠音.wav"
    await _add(media / "原片.mp4", out, track, "audio", "mix", material_mute_original=True)
    assert rms(out, 0.05, 0.65) < 5
    assert rms(out, 1.30, 0.65) < 5
    assert _correlation(_samples(out), _samples(track), 0.80, 1.20, offset=-0.75) > 0.75


async def test_invalid_material_or_bounds_leave_source_and_output_untouched(media, tmp_path):
    src, out = media / "原片.mp4", tmp_path / "无效.mp4"
    saved = src.read_bytes()
    defaults = dict(asset=media / "素材.mp4", kind="video", mode="cover")
    for override in (
        {"asset": media / "缺失.mp4"}, {"asset": media / "叠音.wav"}, {"asset": "https://invalid.example/x.mp4"},
        {"asset": media / "静帧.png", "kind": "audio", "mode": "mix"},
        {"kind": "audio"}, {"mode": "mix"}, {"mode": "bad"}, {"kind": "text"},
        {"start": -0.01}, {"start": 1.75}, {"start": 2.1, "mode": "insert"},
        {"duration": 0}, {"duration": 0.001}, {"duration": float("nan")},
        {"material_in_sec": -0.1}, {"material_in_sec": 1.1},
        {"material_gain_db": 13}, {"material_scale": 0.09}, {"material_scale": 10.1},
        {"material_sound": "yes"}, {"material_mute_original": True},
    ):
        with pytest.raises(NonRetryableTransportError):
            await _add(src, out, **(defaults | override))
        assert not out.exists(), override
    assert src.read_bytes() == saved and not list(tmp_path.iterdir())

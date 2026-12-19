"""Check the actual libass ink, including glyph overhangs and vector artwork."""

import subprocess
from collections import Counter

import pytest

from transports.media_pool import resolve_media_binary
from workflows.runway_media import _titles
from workflows.runway_template import beat_frames


@pytest.mark.parametrize(("width", "height", "seconds"), [(854, 480, 26), (1920, 1080, 3)])
def test_widescreen_titles_leave_the_middle_half_clear(tmp_path, width, height, seconds):
    order = [6, 7, 5, 3, 2, 4, 1, 8]
    script = _titles(order, width=width, height=height, verse_seed=3558942101)
    roles = Counter(line.split(",", 5)[4] for line in script.splitlines() if line.startswith("Dialogue:"))
    assert roles["issue"] == len(order)
    assert {"masthead", "jade", "dress", "verse", "footer", "seal", "brand"} <= roles.keys()
    (tmp_path / "wide.ass").write_text(script, encoding="utf-8")

    # Keep both the full-frame and centre luma checksums in one pass. Only
    # checksums travel through the pipe, even for the complete 624-frame take.
    margin = width // 4
    graph = (
        "[0:v]ass=wide.ass,extractplanes=y,split[all][stage];"
        f"[stage]crop={width - 2 * margin}:{height}:{margin}:0[center]"
    )
    result = subprocess.run(
        [
            resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi",
            "-i", f"color=gray:size={width}x{height}:rate=24:duration={seconds}",
            "-filter_complex", graph, "-map", "[all]", "-map", "[center]",
            "-c:v", "rawvideo", "-threads:v", "1", "-f", "framecrc", "-",
        ],
        cwd=tmp_path, capture_output=True, text=True, check=True, timeout=30,
    )
    full, center = [], []
    for line in result.stdout.splitlines():
        if line and not line.startswith("#"):
            fields = line.split(",")
            (full, center)[int(fields[0])].append(fields[5].strip())
    assert len(full) == len(center) == seconds * 24

    # At 2.5 seconds, the cover has cleared for a clean beauty shot.
    clean = 60
    samples = [*beat_frames(len(order))[:-1], 306, 612]  # Looks, split-screen seal, end brand.
    for frame in samples:
        if frame < len(full):
            assert full[frame] != full[clean], f"Missing artwork at frame {frame}"
    covered = [i for i, crc in enumerate(center) if crc != center[clean]]
    assert not covered, f"Titles overlap the centre on {len(covered)} frames, beginning at {covered[:1]}"


def test_wide_dark_stage_does_not_extend_black_outfit_over_green():
    from workflows.runway_timing import _scores

    # Six columns of green fabric surrounded by eight columns of black stage
    # in the sampled area. The background must not win the colour vote.
    row = bytes([12, 14, 16]) * 9 + bytes([12, 112, 57]) * 6 + bytes([12, 14, 16]) * 9
    wide = _scores(row * 32, wide=True)
    assert wide[8] > wide[4] > 0
    assert _scores(row * 32, wide=False)[8] < _scores(row * 32, wide=False)[4]


def test_wide_missing_look_does_not_flash_a_false_label_or_renumber_finale():
    import re

    from workflows.runway_timing import Layout

    order = [6, 7, 5, 3, 2, 4, 1, 8]
    cuts = [0, 84, 149, 214, 278, 314, 379, 443, 444, 624]
    cues = list(zip([6, 7, 5, 3, 0, 2, 4, 1, 8], cuts[:-1], cuts[1:], strict=True))
    layout = Layout(84, {first: (124, 130, False) for _, first, _ in cues})
    script = _titles(order, width=854, height=480, layout=layout, cues=cues, verse_seed=3558942101)
    labels = [re.sub(r"\{[^}]*\}", "", line.split(",", 9)[-1]).replace(r"\N", " ")
              for line in script.splitlines() if ",issue," in line]
    assert len(labels) == 7 and labels[-1] == "LOOK 08"
    assert "LOOK 07" not in labels
    assert not any(line.startswith("Dialogue: 0,0:00:18.45,") for line in script.splitlines())

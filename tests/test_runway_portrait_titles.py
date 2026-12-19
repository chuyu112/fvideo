"""Render the portrait take's measured cuts on grey, without the original video."""

import re
import subprocess
from collections import defaultdict

from transports.media_pool import resolve_media_binary
from workflows.runway_media import _titles
from workflows.runway_template import issue_labels
from workflows.runway_timing import Layout


def test_portrait_titles_follow_measured_cuts_and_leave_the_model_clear(tmp_path):
    order = [1, 5, 2, 4, 3, 7, 6, 8]
    seed = 400837705
    cuts = [0, 135, 197, 263, 311, 366, 431, 487, 528, 624]
    cues = list(zip([*order[:4], 0, *order[4:]], cuts[:-1], cuts[1:], strict=True))
    layout = Layout(first_cut=54, sides={
        0: (96, 99, True), 135: (43, 49, False), 197: (8, 8, False), 263: (49, 52, False),
        366: (118, 122, True), 431: (96, 96, True), 487: (137, 122, False), 528: (105, 97, False),
    })
    script = _titles(order, width=480, height=854, verse_seed=seed, cues=cues, layout=layout)
    stops = {first: stop for look, first, stop in cues if look}
    names = defaultdict(str)
    issues = {}
    for line in script.splitlines():
        if not line.startswith("Dialogue:"):
            continue
        fields = line.split(",", 9)
        role = fields[4]
        if role not in {"jade", "issue"}:
            continue
        first, stop = (round(float(t.split(":")[-1]) * 24) for t in fields[1:3])
        assert first in stops and first < stop <= stops[first], line
        text = re.sub(r"\{[^}]*\}", "", fields[9]).replace(r"\N", " ")
        if role == "jade":
            names[first] += text
        else:
            assert first not in issues
            issues[first] = text
    assert names == {
        0: "晴水", 135: "紫罗兰", 197: "红翡", 263: "墨翠",
        366: "白冰", 431: "黄翡", 487: "天空蓝", 528: "帝王绿",
    }
    assert issues == dict(zip(stops, (f"LOOK {n}" for n in issue_labels(seed)), strict=True))

    # A single libass pass checks the full page, the central half, and the
    # cover's central half between 16% and 90% height (masthead/footer excluded).
    (tmp_path / "portrait.ass").write_text(script, encoding="utf-8")
    graph = (
        "[0:v]ass=portrait.ass,extractplanes=y,split=3[all][stage][front];"
        "[stage]crop=240:854:120:0[center];[front]crop=240:632:120:137[cover]"
    )
    result = subprocess.run(
        [
            resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi",
            "-i", "color=gray:size=480x854:rate=24:duration=26", "-filter_complex", graph,
            "-map", "[all]", "-map", "[center]", "-map", "[cover]",
            "-c:v", "rawvideo", "-threads:v", "1", "-f", "framecrc", "-",
        ],
        cwd=tmp_path, capture_output=True, text=True, check=True, timeout=30,
    )
    full, center, cover = [], [], []
    for line in result.stdout.splitlines():
        if line and not line.startswith("#"):
            fields = line.split(",")
            (full, center, cover)[int(fields[0])].append(fields[5].strip())
    assert len(full) == len(center) == len(cover) == cuts[-1]
    clean = 60  # The opening beauty shot after the cover has disappeared.
    for frame in stops:
        assert full[frame] != full[clean], f"Missing artwork at frame {frame}"
    for look, first, stop in cues:
        if not look:  # The mid-show seal intentionally sits in the middle.
            continue
        region = cover if first == 0 else center
        for frame in range(first, stop):
            assert region[frame] == region[clean], f"Titles overlap the model at frame {frame}"

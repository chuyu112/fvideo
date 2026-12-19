"""Local finishing of a single runway take. No model calls or generated audio."""

import asyncio
import json
import math
import os
import subprocess
import sys
from array import array
from operator import mul
from pathlib import Path
from tempfile import TemporaryDirectory

from transports.media_pool import MediaProcessPool, resolve_media_binary

from . import runway_template as timeline
from . import runway_timing

_FPS = 24
_BASE = 26
_SHORT_EDGE = {"480p": 480, "720p": 720, "1080p": 1080, "4k": 2160}
_RATIOS = {"9:16", "16:9", "3:4", "4:3", "1:1", "21:9", "adaptive"}
_LOTUS = (
    "m 22 36 b 8 24 13 9 22 1 b 31 9 36 24 22 36 "
    "m 22 36 b 10 38 2 28 1 15 b 11 14 21 21 22 36 "
    "m 22 36 b 34 38 42 28 43 15 b 33 14 23 21 22 36 "
    "m 20 35 l 22 40 24 35"
)
_SEAL = (
    "m 68 0 b 106 0 136 30 136 68 b 136 106 106 136 68 136 "
    "b 30 136 0 106 0 68 b 0 30 30 0 68 0"
)


def _dimensions(ratio: str, resolution: str, source: dict) -> tuple[int, int]:
    """Preserve the display ratio after FFmpeg has applied any camera rotation."""
    if ratio == "adaptive":
        orientation = next(
            (s["rotation"] for s in source.get("side_data_list", []) if "rotation" in s),
            source.get("tags", {}).get("rotate", 0),
        )
        dar = source.get("display_aspect_ratio")
        if dar and dar not in {"N/A", "0:1"}:
            w, h = map(int, dar.split(":"))
        else:
            w, h = source["width"], source["height"]
        if int(orientation) % 180 == 90:
            w, h = h, w
        if min(w, h) <= 0 or max(w, h) > 4 * min(w, h):
            raise ValueError("无法确定自适应画幅，请检查片源尺寸")
    else:
        w, h = map(int, ratio.split(":"))
    edge = _SHORT_EDGE[resolution.lower()]
    long_edge = round(edge * max(w, h) / min(w, h) / 2) * 2
    return (long_edge, edge) if w >= h else (edge, long_edge)


def _titles(
    order: list[int], duration: int = 26, width: int = 1080, height: int = 1920, *,
    palette: tuple[timeline.Look, ...] = timeline.PALETTE,
    verse_seed: int = 0, cues: list[runway_timing.Cue] | None = None, layout: runway_timing.Layout | None = None,
) -> str:
    cues = cues or runway_timing.planned(order, duration)
    # Place each element relative to its own edge. Keep square pixels and unscaled lettering.
    unit = 1080 / min(width, height)
    w, h = round(width * unit), round(height * unit)
    cx, cy = w // 2, h // 2
    # Use the final display shape, including adaptive, rotated and rounded 854×480 takes.
    wide = w >= 1.6 * h
    tall = layout is not None and h >= 1.6 * w
    rail = int(w * 0.24)
    font = {"darwin": "Songti SC", "win32": "SimSun"}.get(sys.platform, "Noto Serif CJK SC")
    lines = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "ScaledBorderAndShadow: yes",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        f"Style: Cover,{font},100,&H00FFFFFF,&H00FFFFFF,&H88000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    def timestamp(t: float) -> str:
        # ASS times are centiseconds. A frame's label starts before its first sample,
        # and disappears before the next shot's first frame, even at very short lengths.
        t = round(t * _FPS) * 100 // _FPS / 100
        return f"0:00:{t:05.2f}"

    def place(
        role: str, start: float, end: float, x: int, y: int, size: int, rgb: str, text: str, extra: str = "",
    ) -> None:
        bgr = rgb[4:] + rgb[2:4] + rgb[:2]
        if wide:
            # Guard against oversized fallback glyphs and English issue numbers.
            # Positions and font sizes below fit the rails without relying on clipping.
            lo, hi = (0, rail) if x < cx else (w - rail, w)
            extra += rf"\clip({lo},0,{hi},{h})"
        lines.append(
            f"Dialogue: 0,{timestamp(start)},{timestamp(end)},Cover,{role},0,0,0,,"
            rf"{{\pos({x},{y})\fs{size}\1c&H{bgr}&{extra}}}{text}"
        )

    def brand(start: float, end: float, look_id: int | None = None) -> None:
        gold = "987535" if look_id in (1, 3, 5, 6, 7) else "C2A060"
        bgr = gold[4:] + gold[2:4] + gold[:2]
        stroke = rf"\an7\p1\1a&HFF&\bord1.6\3c&H{bgr}&\3a&H00&"
        # Only the interlude has no look. Its left panel is a jewellery close-up.
        x, y = (w-206, 87) if wide and look_id is None else (35 if tall else 56, 70)
        place("lotus", start, end, x, y, 40, gold, _LOTUS, stroke)
        if look_id is not None:
            place("brand", start, end, x+55, y+20, 32, gold, "拾花集珠宝", r"\an4\fsp1")

    def column(role: str, text: str, a: float, b: float, x: int, y: int, size: int,
               colour: str, *, gap: int = 3, weight: int = 900) -> None:
        for i, char in enumerate(text):
            edge = r"\bord2.2\3c&HFAFFFF&\3a&H66&" if colour == "004D4A" else ""
            place(role, a, b, x, y + i * (size + gap), size, colour, char, rf"\b{weight}{edge}")

    typography = timeline.selected_typography(verse_seed, order)

    def verse_column(text: str, a: float, b: float, x: int, y: int, look_id: int, ink: str) -> None:
        style = typography[look_id]
        size = style.size
        margin = size // 2 + 14
        x = max(margin, min(w - margin, x))
        spacing = min(round(size * 1.02), (h - y - margin - 70) // (len(text) - 1))
        for i, char in enumerate(text):
            place("verse", a, b, x, y + i * spacing, size, ink, char, rf"\fn{style.family}\b400")

    def rule(a: float, b: float, x: int, y: int, length: int, colour: str) -> None:
        place("rule", a, b, x, y, 1, colour, f"m 0 0 l {length} 0 {length} 3 0 3", r"\an7\p1")

    labels = timeline.issue_labels(verse_seed)

    def folio(number: int, a: float, b: float, x: int, y: int, ink: str,
              *, align: int = 5) -> None:
        family = {"darwin": "Didot", "win32": "Bodoni MT"}.get(sys.platform, "Liberation Serif")
        letters, digits, tracking = (
            (68, 96, 2), (80, 134, 3), (69, 92, 2), (52, 88, 2),
            (78, 155, 2), (73, 100, 4), (82, 158, 3), (66, 98, 2),
        )[number-1]
        label = labels[number-1]
        if number == 8:
            b = min(b, a + 1.2 * scale)
        edge = r"\bord1.6\3c&H251A11&\3a&H64&" if ink == "F9FCFF" else ""
        stacked = tall or number in (1, 4, 8)
        if stacked:
            align = 8
        narrow = r"\fscx82" if number == 8 and x < 100 else ""
        numeral = family
        if not label.isascii():
            numeral = "Xingkai SC" if number == 5 and sys.platform == "darwin" else font
        elif label.isalpha():
            # English words take up to five times the width of one Chinese numeral.
            digits = min(digits, letters+9)
        if tall:
            # Keep both lines inside the side margin, including LOOK / THREE.
            letters = min(letters, 63)
            if label.isascii() and label.isalpha():
                digits = min(digits, 250 // len(label))
            narrow = r"\fscx92"
        if wide and not stacked:
            # Keep even LOOK SEVEN inside the outer column.
            advance = letters * 3.4 + digits * (len(label) * 0.75 if label.isascii() else 1)
            narrow = rf"\fscx{min(100, int((w * .235 - 72) * 100 / advance))}"
        slant = r"\i1" if number == 5 else ""
        turn = r"\frz-90" if number == 6 and portrait and not tall and x != cx else ""
        separator = r"\N" if stacked else " "
        caption = rf"LOOK{separator}{{\i0\fn{numeral}\fsp0\fs{digits}}}{label}"
        place("issue", a, b, x, y, letters, ink, caption,
              rf"\an{align}\fn{family}\fsp{tracking}{slant}{turn}{narrow}{edge}")

    def corners(end: float) -> None:
        # Fine open corners, inset independently from all four edges.
        for x, dx in ((36, 1), (w-36, -1)):
            for y, dy in ((38, 1), (h-38, -1)):
                path = (f"m 0 {dy*108} l 0 0 {dx*90} 0 {dx*90} {dy*2} "
                        f"{dx*2} {dy*2} {dx*2} {dy*108}")
                place("corner", 0, end, x, y, 1, "888888", path, r"\an7\p1\1a&H22&")

    scale = duration / _BASE
    portrait = h > w
    # Large jade lettering clears the first close-up. The publication title and
    # verse keep their own reading time, bounded by the actual first outfit.
    cover_end = min(2.0 * scale, cues[0][2] / _FPS)
    jade_end = min(1.8 * scale, cover_end, layout.first_cut / _FPS if layout else duration)
    black, ivory, seal = "100F0F", "FFFAEE", "AB211F"
    if tall and duration >= 13:
        # Read the actual backdrop, not the garment swatch. The cover must
        # disappear as a unit before a close-up, including the masthead.
        cover_end = min(cover_end, layout.first_cut / _FPS)
        paper = ivory if layout.sides[0][0] < 135 else black
        corners(jade_end)
        place("masthead", 0, cover_end, cx, 118, 110, paper, "「东方霓裳」", r"\b900\fsp-3")
        place("stamp", 0, cover_end, 79, 69, 1, seal, "m 0 0 l 96 0 96 96 0 96", r"\an7\p1")
        for x, word in ((148, "东方"), (106, "霓裳")):
            column("stamp", word, 0, cover_end, x, 96, 41, ivory, gap=1)
        place("lotus", 0, cover_end, 72, 200, 1, "C6A360", _LOTUS,
              r"\an7\p1\1a&HFF&\bord2.4\3a&H00&\3c&H68ACCE&")
        place("brand", 0, cover_end, 126, 220, 36, "FAE4AE", "拾花集珠宝",
              r"\an4\b700\fsp1\bord1.4\3c&H273744&\3a&H55&")
        folio(1, 0, jade_end, w-128, 54, paper)
        verse_column(timeline.COVER_VERSE, 0, jade_end, 102, 611, order[0], paper)
        place("footer", 0, jade_end, cx, h-72, 39, black, "BEYOND ORDINARY", r"\fnTimes New Roman\fsp8")
        rule(0, jade_end, cx-426, h-72, 122, black)
        rule(0, jade_end, cx+304, h-72, 122, black)
    elif wide and duration >= 13:
        # The model's face can reach the top of a wide shot. Bind the masthead
        # and square seal to the left edge, and the folio and verse to the right.
        paper = ivory if order[0] in (2, 4, 5, 8) else black
        if layout:
            paper = ivory if layout.sides[0][0] < 142 else black
            cover_end = min(cover_end, layout.first_cut / _FPS)
        corners(jade_end)
        place("stamp", 0, cover_end, 68, 72, 1, seal, "m 0 0 l 76 0 76 76 0 76", r"\an7\p1")
        for x, word in ((123, "东方"), (89, "霓裳")):
            column("stamp", word, 0, cover_end, x, 93, 33, ivory, gap=1)
        place("masthead", 0, cover_end, 143, 110, min(56, (rail-146)//6), paper,
              "「东方霓裳」", r"\an4\b900\fsp-2")
        place("lotus", 0, cover_end, 70, h-114, 1, "C6A360", _LOTUS,
              r"\an7\p1\1a&HFF&\bord2.4\3a&H00&\3c&H68ACCE&")
        place("brand", 0, cover_end, 126, h-94, 36, paper, "拾花集珠宝", r"\an4\b700\fsp2")
        folio(1, 0, jade_end, w-173, 63, paper)
        verse_column(timeline.COVER_VERSE, 0, cover_end, w-169, 316, order[0], paper)
        place("footer", 0, jade_end, w-74, h-94, 30, paper,
              "BEYOND ORDINARY", r"\an6\fnTimes New Roman\fsp4")
    elif duration >= 13:
        # The masthead, the two columns of type and the seals share one baseline grid.
        paper = ivory if order[0] in (2, 4, 5, 8) else black
        corners(jade_end)
        place("masthead", 0, jade_end, cx-24, 129, 115, paper, "「东方霓裳」", r"\b900\fsp-3")
        verse_column(timeline.COVER_VERSE, 0, jade_end, 91, 393, order[0], paper)
        if round(jade_end * _FPS) < round(cover_end * _FPS):
            brand(jade_end, cover_end, order[0])
            place("masthead", jade_end, cover_end, cx, 85, 95, ivory, "「东方霓裳」",
                  r"\b900\bord2.5\3c&H131313&\3a&H40&")
            verse_column(timeline.COVER_VERSE, jade_end, cover_end, 62, 260, order[0], ivory)
        place("stamp", 0, jade_end, cx-427, 76, 1, seal,
              "m 0 3 l 3 0 105 0 108 3 108 105 105 108 3 108 0 105", r"\an7\p1")
        for dx, word in ((-351, "东方"), (-396, "霓裳")):
            column("stamp", word, 0, jade_end, cx+dx, 107, 45, ivory, gap=1)
        # The gold wordmark is separate from the editorial vermilion seal.
        place("lotus", 0, jade_end, 72, 222, 1, "C6A360", _LOTUS,
              r"\an7\p1\1a&HFF&\bord2.4\3a&H00&\3c&H68ACCE&")
        place("brand", 0, jade_end, 125, 242, 32, "FAE4AE", "拾花集珠宝",
              r"\an4\b700\fsp1\bord1.4\3c&H273744&\3a&H55&")
        folio(1, 0, jade_end, cx+382, 48, paper)
        place("footer", 0, jade_end, cx, h-70, 37, paper, "BEYOND ORDINARY", r"\fnTimes New Roman\fsp8")
        rule(0, jade_end, cx-415, h-70, 126, paper)
        rule(0, jade_end, cx+289, h-70, 126, paper)
    else:
        brand(0, cover_end, order[0])

    # Names change on the first frame of each outfit. The seal stays inside the
    # actual split-screen panel even when it starts after the intended beat.
    count = 0
    for look_id, first, stop in cues:
        if not look_id:
            stamp_start = max(first / _FPS, min(12.5 * scale, stop / _FPS - 0.6 * scale))
            stamp_end = stop / _FPS
            if not tall:
                brand(stamp_start, stamp_end)
            sx, sy = (w-109, 108) if wide else (cx, cy)
            place("seal", stamp_start, stamp_end, sx-34, sy-34, 1, "271F19", _SEAL,
                  r"\an7\p1\fscx50\fscy50\bord2\3a&H00&\3c&H7BB6D7&")
            for char, dx, dy in (("东", -21, -22), ("方", 21, -22), ("霓", -21, 22), ("裳", 21, 22)):
                place("seal", stamp_start, stamp_end, sx+dx//2, sy+dy//2, 22, "ECC979", char)
            continue
        index = min(count, len(order) - 1)
        count += 1
        start, end = first / _FPS, stop / _FPS
        if stop == duration * _FPS:
            end = min(end, max(23.8 * scale, start + 1 / _FPS))
        if layout:
            end = min(end, layout.title_stops.get(first, stop) / _FPS)
        look = palette[look_id - 1]
        costume, jade = look.costume, look.jade
        left, right, busy = layout.sides[first] if layout else (165, 165, False)
        pale = ("CEF5E4", "FFE6BE", "F4F8FF", "F7F2E7", "ECD7FF", "CEE9FF", "FFDB85", "FBE0A8")
        dark = ("004D4A", "750E12", "29374C", "100F11", "502053", "063C69", "502D0C", "004C34")
        if look.hex:
            rgb = bytes.fromhex(look.hex)
            light_ink = "".join(f"{round(c*.32 + 173):02X}" for c in rgb)
            dark_ink = "".join(f"{round(c*.44):02X}" for c in rgb)
        else:
            light_ink, dark_ink = pale[look_id-1], dark[look_id-1]
        if tall:
            # In a walking shot the sleeves and skirt widen towards the foot
            # of the page. Keep type high, and clear it before the approach.
            if stop - first == 1 and duration >= 13:
                continue
            if first == 0 and duration >= 13:
                tone = light_ink if left < 135 else dark_ink
                size = min(218, 622 // max(1, len(jade)-1))
                column("jade", jade[0], 0, jade_end, 148, 391, size, tone)
                column("jade", jade[1:], 0, jade_end, w-148, 391, size, tone, gap=-4)
                column("dress", costume, 0, jade_end, w-103, 385+size*max(1, len(jade)-1), 84, tone)
                continue
            number = index + 1
            mirror = number in (3, 5)
            name_x, issue_x = (w-128, 120) if mirror else (128, w-120)
            ink = light_ink if (right if mirror else left) < 115 else dark_ink
            other = light_ink if (left if mirror else right) < 115 else dark_ink
            # Clear the finale's text together with the folio, before the
            # hands lift the skirt into the lower ends of the two columns.
            end = min(end, start + (min(1.2 * scale, 1.2) if number == 8 else 1.85))
            # Short clips have a standalone brand at the top of the first column.
            top = 162 if first == 0 else 70
            size = min(178 if busy else 202, (590-top) // len(jade))
            column("jade", jade, start, end, name_x, top+size//2, size, ink, gap=-3)
            baseline = top + size * len(jade)
            rule(start, end, name_x-42, baseline+18, 84, ink)
            column("dress", costume, start, end, name_x, baseline+90, 77, ink, gap=5)
            folio(number, start, end, issue_x, 64, other)
            verse_column(timeline.VERSES.get(jade, look.verse), start, end, issue_x, 366, look_id, other)
            continue
        if wide:
            # Alignment reserves at least one frame for each requested outfit,
            # even when the take omits it. Never flash that placeholder label.
            if layout and stop - first == 1 and duration >= 13:
                continue
            cover = first == 0 and duration >= 13
            number = index + 1
            # Anchor the two text groups independently. Never run the footer
            # through the dress, or split a name across the model's head.
            ink = light_ink if left < 121 else dark_ink
            other = light_ink if right < 121 else dark_ink
            name_end = jade_end if cover else end
            stack_dress = not cover and len(jade) <= 2
            size = min(216 if busy else 244, (680 if cover else 774) // len(jade))
            top = cy - (len(jade)-1) * (size-3) // 2 - (102 if stack_dress else 0)
            column("jade", jade, start, name_end, 165, top, size, ink, gap=-3)
            if stack_dress:
                rule(start, name_end, 120, 703, 90, ink)
                column("dress", costume, start, name_end, 165, 784, 76, ink, gap=5)
            else:
                dress_top = cy + size // 2 - 77 * (len(costume)-1) // 2
                column("dress", costume, start, name_end, 333, dress_top, 72, ink, gap=5)
            if not cover:
                if number in (1, 4, 8):
                    folio(number, start, end, w-163, 48, other)
                else:
                    folio(number, start, end, w-68, 101 + (number % 3)*12, other, align=6)
                verse = timeline.VERSES.get(jade, look.verse)
                verse_column(verse, start, end, w-157, 349, look_id, other)
                if look_id in (5, 6, 7, 8):
                    place("footer", start, end, w-68, h-76, 28, other,
                          "BEYOND THE ORDINARY", r"\an6\fnTimes New Roman\fsp2")
            continue
        if first == 0 and duration >= 13:
            tone = light_ink if order[0] in (2, 4, 5, 8) else dark_ink
            size = min(248, (h-500)//(len(jade)-1)) if len(jade) >= 3 else 286
            top = 396 if portrait else 361
            column("jade", jade[0], 0, jade_end, 295, top, size, tone)
            column("jade", jade[1:], 0, jade_end, w-191 if len(jade) >= 3 else w-225, top, size, tone, gap=-4)
            column("dress", costume, 0, jade_end, w-122 if len(jade) >= 3 else w-178,
                   top+size*(len(jade)-1)-23, 92, tone)
            # The cover cuts to a bare beauty close-up in the reference film.
            continue

        ink = light_ink if (left+right) / 2 < 112 or (look_id == 7 and left+right < 320) else dark_ink
        size = 196 if busy else 232
        if len(jade) >= 3:
            size = min(184 if busy else 202, (h-334)//len(jade))
        # Mirror the print columns when the model enters from the left.
        mirror = look_id == 2 and (busy or min(left, right) < 65)
        side = 136 if busy else 170
        wide_crown = look_id == 8 and busy and left+right < 150
        if wide_crown:
            size, side = (128 if index == 7 else 146), 91
        x = w-side if mirror else side
        top = 197 if portrait else 183
        number = index + 1
        verse = timeline.VERSES.get(jade, look.verse)
        # Wide, still portraits have room for a spread. In close-ups the same
        # type recedes to the sides, leaving the eyes and jewellery clear.
        if (not busy or (number == 4 and left+right > 270)) and portrait and number in (4, 6, 7) and len(jade) <= 3:
            size = {4: 307, 6: 281, 7: 339}[number] if len(jade) == 2 else 248
            top = size // 2 + 39
            column("jade", jade[0], start, end, 201, top, size, ink)
            column("jade", jade[1:], start, end, w-201, top, size, ink, gap=-4)
            baseline = top + size * (len(jade)-1) - size // 2
            column("dress", costume, start, end, 128, top+size//2+64, 86, ink)
            if number in (4, 6):
                folio(number, start, end, cx, 24 if number == 4 else 84, ink)
            else:
                folio(number, start, end, w-62, baseline+61, ink, align=6)
            verse_column(verse, start, end, w-108, baseline+177, look_id, ink)
        elif not busy and not mirror and portrait and number in (3, 5):
            size = min(150, 405//len(jade))
            heading = "F9FCFF" if number == 3 and right < 150 else ink
            place("jade", start, end, cx, 108, size, heading, jade, r"\b900")
            separate_line = number == 5 or labels[number-1].isalpha()
            if separate_line:
                folio(number, start, end, 54, 271, heading, align=4)
            else:
                folio(number, start, end, cx+size*len(jade)//2+14, 123, heading, align=4)
            column("dress", costume, start, end, 108, 407 if separate_line else 249, 74, ink)
            verse_column(verse, start, end, w-111, 343, look_id, ink)
        else:
            if look_id == 4 and busy and portrait:
                top = h-705
            if number == 1:
                folio(number, start, end, side if mirror else w-side, 42, ink)
            elif number == 2:
                folio(number, start, end, 69 if mirror else w-69, 96, ink, align=4 if mirror else 6)
            elif number == 8:
                folio(number, start, end, x, 24, ink)
                top = max(top, 200+size//2)
            elif number == 3:
                heading = "F9FCFF" if left < 155 else ink
                folio(number, start, end, w-52 if mirror else 52, 78, heading, align=6 if mirror else 4)
                top = max(top, 144+size//2)
            elif number == 5:
                folio(number, start, end, 52 if mirror else w-52, 89, ink, align=4 if mirror else 6)
            elif number == 7:
                folio(number, start, end, 58 if mirror else w-58, top-35, ink, align=4 if mirror else 6)
            elif number == 4:
                folio(number, start, end, side if mirror else w-side, 36, ink)
            elif portrait:
                folio(number, start, end, 89 if mirror else w-89, 54, ink, align=4)
            else:
                folio(number, start, end, 60 if mirror else w-60, 93, ink, align=4 if mirror else 6)
            # Keep both costume characters above the footer on square and landscape frames.
            if not portrait and len(jade) >= 3:
                size = min(size, (h-top-200)//len(jade))
            column("jade", jade, start, end, x, top, size, ink, gap=-3)
            column("dress", costume, start, end, x, top+size*len(jade)+10, 76, ink, gap=4)
            verse_top = min(top+146, h-390)
            if number == 6 and portrait:
                verse_top = 688
            if mirror and portrait:
                verse_top = h-652
            if portrait and number == 8 and wide_crown:
                # Use the upper-right margin above the projecting wings of the crown.
                verse_top = 84
            verse_column(verse, start, end, side if mirror else w-side, verse_top, look_id, ink)
        if look_id in (5, 6, 7, 8):
            place("footer", start, end, cx, h-38, 29, ivory, "BEYOND THE ORDINARY", r"\fnTimes New Roman\fsp3")
    brand(timeline.ENDING_START * scale, duration, order[-1])
    return "\n".join(lines) + "\n"


def _run(tool: str, args: list[str], workdir: Path) -> str:
    try:
        result = subprocess.run(
            [resolve_media_binary(tool), "-v", "error", *args],
            cwd=workdir, capture_output=True, text=True, errors="replace",
            stdin=subprocess.DEVNULL, timeout=900 if tool == "ffmpeg" else 30, check=True,
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"{tool} 处理素材失败，{exc.stderr.strip()[-600:]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{tool} 后期处理超时") from exc
    return result.stdout


def _check_length(
    path: Path, stream: str, minimum: float, workdir: Path, *, original_audio: bool = False,
) -> dict:
    probe = json.loads(_run("ffprobe", [
        "-protocol_whitelist", "file", "-select_streams", stream, "-show_streams", "-show_format",
        "-of", "json", str(path),
    ], workdir))
    if not probe.get("streams"):
        if original_audio:
            raise ValueError("模型返回的视频没有原声音轨。已保留原视频，请检查平台返回结果。")
        raise ValueError("所选 BGM 文件没有音轨" if stream == "a:0" else f"{path.name} 没有视频轨")
    meta = probe["streams"][0]
    duration = meta.get("duration") or probe.get("format", {}).get("duration")
    if not duration or not math.isfinite(float(duration)) or float(duration) < minimum - 0.001:
        if original_audio:
            raise ValueError("模型原声时长不足，已保留原视频，请检查平台返回结果。")
        raise ValueError(f"{path.name} 时长不足，需要至少 {minimum:.3f} 秒")
    return meta


def _audio_filter(duration: int) -> str:
    # Preserve the supplied WAV's speed. For long takes, loop an integer number of
    # seconds inside the main phrase, then play the original closing hits exactly once.
    # Only the first five seconds precede the downbeat. These cuts have 2.6 dB peak
    # headroom and can otherwise fall just below the -16 LUFS gate.
    if duration == _BASE:
        return "atrim=duration=26,asetpts=PTS-STARTPTS"
    prefix = "volume=1dB," if duration <= 5 else ""
    if duration > _BASE:
        repeat = duration - _BASE
        prefix = (
            "asplit[head][tail];[head]atrim=end=19.04[a];"
            f"[tail]atrim=start={19-repeat}:end={_BASE},asetpts=PTS-STARTPTS[b];"
            "[a][b]acrossfade=d=0.04,"
        )
    fade = 0.06 if duration >= _BASE else 0.16
    return f"{prefix}atrim=duration={duration},asetpts=PTS-STARTPTS,afade=t=out:st={duration-fade:.3f}:d={fade}"


def verify_soundtrack(movie: Path, bgm: Path, duration: int) -> None:
    """Compare the exported track to the actual edit of the supplied WAV at playback time."""
    if type(duration) is not int or not 2 <= duration <= 45:
        raise ValueError("时长须为 2 至 45 秒的整数")
    movie, bgm = Path(movie).resolve(), Path(bgm).resolve()
    rate = 8000
    count = duration * rate * 2

    def decode(path: Path, filters: str) -> array:
        # Stereo keeps a wrong channel visible. Resampling suppresses high-frequency
        # AAC artifacts, first_pts also accounts for delays in the MP4 timeline.
        data = subprocess.run([
            resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-xerror",
            "-protocol_whitelist", "file", "-i", str(path), "-map", "0:a:0",
            "-af", f"{filters},aresample={rate}:first_pts=0", "-t", str(duration),
            "-ac", "2", "-f", "s16le", "pipe:1",
        ], check=True, capture_output=True, timeout=60).stdout
        pcm = array("h", data)
        if sys.byteorder != "little":
            pcm.byteswap()
        if len(pcm) < count - round(0.025 * rate * 2):
            raise ValueError(f"{path.name} 解码后的音轨不足 {duration} 秒")
        return pcm

    try:
        streams = json.loads(_run("ffprobe", [
            "-protocol_whitelist", "file", "-select_streams", "a", "-show_entries", "stream=duration",
            "-of", "json", str(movie),
        ], movie.parent)).get("streams", [])
        if len(streams) != 1:
            raise ValueError("原版配乐成片必须恰好包含一条音轨")
        if not abs(float(streams[0].get("duration") or 0) - duration) <= 0.025:
            raise ValueError("原版配乐成片音轨时长不符")
        expected = decode(bgm, _audio_filter(duration))
        actual = decode(movie, "anull")
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        raise ValueError("无法解码或核对原版配乐") from exc

    # Normalized correlation tolerates loudness correction. Check each half-second
    # separately so a short substitution cannot hide in the rest of a long take.
    def power(samples: array) -> int:
        return sum(map(mul, samples, samples))

    ref, out = power(expected), power(actual)
    if not ref or not out:
        raise ValueError("原版配乐或导出音轨为空或静音")
    for start in range(0, count, rate):
        x, y = expected[start:start+rate], actual[start:start+rate]
        a, b = power(x), power(y)
        if max(a / ref, b / out) < 1e-4 / (2 * duration):
            continue  # Both windows are at least 40 dB below their respective mean.
        if not a or not b or sum(map(mul, x, y)) < 0.94 * math.sqrt(a * b):
            raise ValueError(f"成片在 {start / (2 * rate):.1f} 秒处的音轨与原版配乐不符")


def _original_audio_filter(source: Path, audio: dict, video: dict, duration: int, workdir: Path) -> str:
    # Preserve the model's relative audio start, including encoder delay. Limit corrections
    # to the end of the take, and leave the level alone when it is already within range.
    offset = float(audio.get("start_time") or 0) - float(video.get("start_time") or 0)
    align = (
        f"asetpts=PTS-STARTPTS+({offset:.6f})/TB,aresample=48000:first_pts=0,"
        f"atrim=duration={duration},apad=whole_len={duration * 48000}"
    )
    # Analyze exactly the stream and interval we will export, without decoding 4K video.
    preview = workdir / "original.wav"
    _run("ffmpeg", [
        "-nostdin", "-xerror", "-protocol_whitelist", "file", "-i", str(source),
        "-map", "0:a:0", "-af", align, "-c:a", "pcm_f32le", str(preview),
    ], workdir)
    stats = asyncio.run(MediaProcessPool().measure_loudness(preview))
    lufs, peak = stats["integrated_lufs"], stats["true_peak_dbtp"]
    if lufs <= -70 or peak is None:
        raise ValueError("模型原声音轨为空或静音。已保留原视频，请检查平台返回结果。")
    gain = 0.0 if -16 <= lufs <= -12 else -14 - lufs
    gain = min(gain, -1.5 - peak)
    return f"{align},volume={gain:.2f}dB"


async def _check(staged: Path, duration: int, width: int, height: int, silent_audio: bool = False) -> Path:
    pool = MediaProcessPool()
    if silent_audio:
        meta = await pool.probe(staged)
        if meta["has_audio"] or not meta["has_video"] or not meta["size_bytes"]:
            raise ValueError("无声成片必须包含有效画面且没有音轨")
    else:
        report = await pool.gate_check(staged, max_av_drift_sec=0.05, repair_loudness=True)
        if not report["passed"]:
            raise ValueError("成片音画检查失败，" + "、".join(report["blocking_issues"]))
        meta = report["probe"]
    frames = duration * _FPS
    if (meta["width"], meta["height"], meta["fps"], meta["video_frames"]) != (width, height, _FPS, frames):
        raise ValueError(f"成片应为 {width}×{height}、24 帧每秒、共 {frames} 帧")
    if (abs((meta["video_duration_sec"] or 0) - duration) > 0.001
            or (not silent_audio and abs((meta["audio_duration_sec"] or 0) - duration) > 0.025)):
        raise ValueError(f"成片音画时长应为 {duration} 秒")
    return Path(meta["path"])


def finish(
    source: Path, output: Path, *, bgm: Path | None, titles: bool, order: list[int],
    duration: int = 26, ratio: str = "9:16", resolution: str = "480p", verse_seed: int = 0,
    palette: tuple[timeline.Look, ...] = timeline.PALETTE, silent_audio: bool = False,
) -> Path:
    """Finish one take with either no sound, the supplied BGM, or the model's first audio stream."""
    if not 1 <= len(order) <= 8 or len(order) != len(set(order)) or any(
        type(i) is not int or not 1 <= i <= len(palette) for i in order
    ):
        raise ValueError("请从色卡中选择一至八套不重复的造型")
    if type(duration) is not int or not 2 <= duration <= 45:
        raise ValueError("时长须为 2 至 45 秒的整数")
    if ratio not in _RATIOS or resolution.lower() not in _SHORT_EDGE:
        raise ValueError("不支持所选画幅或分辨率")
    source, output = Path(source).resolve(), Path(output)
    inputs = [source] if bgm is None else [source, Path(bgm).resolve()]
    if output.suffix.lower() != ".mp4" or output.is_symlink() or output.resolve() in inputs:
        raise ValueError("成片输出须为独立的 MP4 文件")
    if silent_audio:
        inputs = [source]
    for path in inputs:
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"本地素材不存在或为空，{path.name}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".runway-", dir=output.parent) as temporary:
        workdir = Path(temporary).resolve()
        staged = workdir / "runway.mp4"
        frames = duration * _FPS
        freeze = round(25 * _FPS * (duration / _BASE))
        meta = _check_length(source, "v:0", freeze / _FPS, workdir)
        audio_options = ["-an"]
        if not silent_audio:
            if bgm is None:
                audio = _check_length(source, "a:0", freeze / _FPS - 0.05, workdir, original_audio=True)
                audio_map = "0:a:0"
                audio_filter = _original_audio_filter(source, audio, meta, duration, workdir)
            else:
                _check_length(inputs[1], "a:0", min(duration, _BASE), workdir)
                audio_map = "1:a:0"
                audio_filter = _audio_filter(duration)
            audio_options = ["-map", audio_map, "-af", audio_filter, "-c:a", "aac", "-b:a", "160k"]
        width, height = _dimensions(ratio, resolution, meta)
        video = (
            "setpts=PTS-STARTPTS,fps=24:start_time=0,"
            f"scale=w='max(2,min({width},round({height}*dar/2)*2))':"
            f"h='max(2,min({height},round({width}/dar/2)*2))',"
            f"setsar=1,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,"
            f"trim=end_frame={freeze},tpad=stop_mode=clone:stop={frames - freeze}"
        )
        if titles:
            cues, layout = runway_timing.analyse(source, order, duration, width > height, tall=height >= 1.6 * width)
            script = _titles(order, duration, width, height, cues=cues, layout=layout, verse_seed=verse_seed,
                             palette=palette)
            (workdir / "runway.ass").write_text(script, encoding="utf-8")
            video += ",ass=runway.ass"
        _run("ffmpeg", [
            "-nostdin", "-xerror",
            *(arg for path in inputs for arg in ("-protocol_whitelist", "file", "-i", str(path))),
            "-map", "0:v:0", "-vf", video,
            "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p",
            *audio_options, "-map_metadata", "-1", "-map_chapters", "-1",
            "-movflags", "+faststart", str(staged),
        ], workdir)
        validated = asyncio.run(_check(staged, duration, width, height, silent_audio))
        if not silent_audio and bgm is not None:
            verify_soundtrack(validated, inputs[1], duration)
        os.replace(validated, output)
    return output

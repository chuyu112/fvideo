"""Align the ordered TVC colour cues to the rendered take at 24 fps."""

import colorsys
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from transports.media_pool import resolve_media_binary
from workflows import runway_template as timeline

# Half-open frame intervals. Look 0 is the split-screen interlude.
Cue = tuple[int, int, int]
_W, _H = 24, 32


def planned(order: list[int], duration: int) -> list[Cue]:
    cuts = timeline.beat_frames(len(order), duration)
    split, resume = (round(t * 24 * duration / 26) for t in (timeline.INTERLUDE_START, timeline.INTERLUDE_END))
    cues = []
    for look, start, end in zip(order, cuts[:-1], cuts[1:], strict=True):
        if start < split and end >= resume:
            cues.extend([(look, start, split), (0, split, resume)])
            if end > resume:
                cues.append((look, resume, end))
        else:
            cues.append((look, start, end))
    return cues


def _colour(r: int, g: int, b: int) -> int:
    value = max(r, g, b)
    chroma = value - min(r, g, b)
    if chroma < 24:
        return 4 if value < 61 else 3 if value >= 155 else -1
    hue = colorsys.rgb_to_hsv(r, g, b)[0] * 360
    if hue < 13 or hue >= 330:
        return 2 if chroma > 0.45 * value else -1  # exclude skin
    if hue < 30:
        return -1
    if hue < 66:
        return 7
    # Deep jade silk can skew toward cyan under the cool finale lights.
    # Reserve the brighter, translucent greens for the 晴水 look.
    if hue < 150 or (hue < 168 and value < 125 and chroma > value * 0.4):
        return 8
    if hue < 187:
        return 1
    return 6 if hue < 253 else 5


def _scores(frame: bytes, wide: bool) -> list[float]:
    # Sample the garment, favouring the lower half over faces, lights and the backdrop.
    votes = [0] * 10
    centre = [0] * 10
    mono = size = 0
    for y in range(12, 30):
        for x in range(5, 19):
            p = (y * _W + x) * 3
            r, g, b = frame[p:p+3]
            colour = _colour(r, g, b)
            votes[colour] += 1
            if wide and 9 <= x < 15:
                centre[colour] += 1
            if (8 <= x < 16) if wide else (y >= 21):
                mono += max(r, g, b) - min(r, g, b) <= 6
                size += 1
    # The interlude's eye panel is monochrome while the other two panels stay in colour.
    if mono >= size * 0.94:
        outside = frame[:_W * 12 * 3] if not wide else b"".join(
            frame[i:i+18] + frame[i+54:i+72] for i in range(0, len(frame), _W * 3)
        )
        if sum(max(pixel)-min(pixel) > 22 for pixel in zip(*[iter(outside)]*3)) > len(outside) / 30:
            votes[0] = 300
    if wide and not votes[0]:
        # A long shot on a black stage used to outvote the coloured outfit
        # and keep the previous 墨翠 caption up. Weight the central six of
        # fourteen columns threefold, retaining the original score scale.
        return [min(1.2, (v + 2*c) * 14 / (26*160)) for v, c in zip(votes[:9], centre[:9], strict=True)]
    return [min(1.2, count / 160) for count in votes[:9]]


def _align(cues: list[Cue], frames: list[list[float]]) -> list[Cue]:
    """Find one ordered path; ordinary close-ups must not consume another costume."""
    n = len(frames)
    if n != cues[-1][2]:
        return cues
    # If there is no split panel, don't stamp a seal over a full-colour shot.
    if sum(f[0] > 0 for f in frames) < max(2, round(n / 100)):
        i = next(i for i, cue in enumerate(cues) if cue[0] == 0)
        cues = cues[:i] + cues[i+1:]
        if len(cues) == 2 and cues[0][0] == cues[1][0]:
            return [(cues[0][0], 0, n)]
    # Cost of moving a boundary increases with distance from the planned cut.
    # In the absence of visual evidence the original frame wins.
    paths = {0: (0.0, (0,))}
    for t, evidence in enumerate(frames):
        updated = {}
        for i, (look, start, _) in enumerate(cues):
            best = paths.get(i)
            if i and i-1 in paths and abs(t-start) <= n * 0.16:
                score, starts = paths[i-1]
                candidate = score - 25 * abs(t-start) / n
                if best is None or candidate > best[0]:
                    best = (candidate, (*starts, t))
            if best is not None:
                updated[i] = (best[0] + evidence[look], best[1])
        paths = updated
    starts = (*paths[len(cues)-1][1], n)
    return [(look, starts[i], starts[i+1]) for i, (look, _, _) in enumerate(cues)]


@dataclass(frozen=True)
class Layout:
    first_cut: int
    sides: dict[int, tuple[float, float, bool]]
    title_stops: dict[int, int] = field(default_factory=dict)


def _closeup(frame: bytes) -> bool:
    # Don't print over a face or fingers that now fill the upper half of the frame.
    pixels = iter(frame[:len(frame)//2])
    return sum(r > 113 and b > 47 and 13 < r-g < 104 and r > b+15
               for r, g, b in zip(pixels, pixels, pixels, strict=True)) > _W*_H*0.14


def _layout(cues: list[Cue], frames: list[bytes]) -> Layout:
    # Hold typography steady across each outfit. Find the first change of scale
    # so a full-page masthead never follows a hard cut into a beauty close-up.
    first_cut = cues[0][2]
    for t in range(1, first_cut):
        if sum(abs(a-b) for a, b in zip(frames[t-1], frames[t], strict=True)) > 30 * len(frames[t]):
            first_cut = t
            break
    sides = {}
    title_stops = {}
    for look, start, stop in cues:
        if look == 0:
            continue
        if start:
            for t in range(start+12, stop):
                delta = sum(abs(a-b) for a, b in zip(frames[t-1], frames[t], strict=True)) / len(frames[t])
                if (delta > 24 and _closeup(frames[t])) or (stop == len(frames) and delta > 40):
                    title_stops[start] = t
                    break
        left, right, crowded = [], [], []
        for frame in frames[start:stop:3]:
            for edge, levels in ((1, left), (17, right)):
                pixels = [frame[(y*_W+x)*3+1] for y in range(4, 11) for x in range(edge, edge+6)]
                levels.append(sum(pixels) / len(pixels))
                crowded.append(max(pixels)-min(pixels))
        sides[start] = (sum(left)/len(left), sum(right)/len(right), max(crowded) > 125)
    return Layout(first_cut, sides, title_stops)


def _portrait_cuts(cues: list[Cue], frames: list[bytes], scores: list[list[float]]) -> list[Cue]:
    """Prefer visible cuts to a few frames of uncertain colour at the edge of a shot."""
    result = cues.copy()
    for i in range(1, len(result)):
        previous, start, cut = result[i-1]
        following, _, stop = result[i]
        if not previous or not following:
            continue
        # A tinted outfit can be assigned just one placeholder frame. Recover
        # its end only at a hard cut with sustained evidence for the next look.
        collapsed = cut - start == 1
        limit = min(stop - 3, cut + (len(frames) // 10 if collapsed else 4))
        for t in range(max(start+1, cut-4), limit+1):
            if not all(s[following] >= .5 for s in scores[t:t+3]):
                continue
            if collapsed and t > cut and scores[t-1][following] >= .4:
                continue
            change = sum(abs(a-b) for a, b in zip(frames[t-1], frames[t], strict=True))
            if change > 36 * len(frames[t]):
                result[i-1] = previous, start, t
                result[i] = following, t, stop
                break
    return result


def analyse(source: Path, order: list[int], duration: int, wide: bool, *,
            tall: bool = False) -> tuple[list[Cue], Layout]:
    cues = planned(order, duration)
    # Match the exact source clock and final hold used by runway_media.finish.
    freeze = round(25 * 24 * (duration / 26))
    vf = f"setpts=PTS-STARTPTS,fps=24:start_time=0,trim=end_frame={freeze},scale={_W}:{_H}:flags=area,format=rgb24"
    raw = subprocess.run([
        resolve_media_binary("ffmpeg"), "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-i", str(source),
        "-map", "0:v:0", "-vf", vf, "-f", "rawvideo", "-",
    ], capture_output=True, timeout=120, check=True).stdout
    stride = _W * _H * 3
    frames = [raw[i:i+stride] for i in range(0, len(raw), stride)]
    if not frames:
        raise ValueError("无法读取走秀画面")
    frames.extend([frames[-1]] * (duration * 24 - len(frames)))
    # The eight-class detector cannot reliably distinguish neighbouring green
    # shades. Retain the authored frame boundaries rather than mislabelling them.
    if any(i > len(timeline.LOOKS) for i in order):
        return cues, _layout(cues, frames)
    scores = [_scores(frame, wide) for frame in frames]
    aligned = _align(cues, scores)
    if tall:
        aligned = _portrait_cuts(aligned, frames, scores)
    # On the last two frames of a tinted split-screen dissolve, the monochrome
    # detector can switch off before the next costume is actually visible.
    for i, (look, start, stop) in enumerate(aligned):
        if look or i+1 == len(aligned):
            continue
        following, _, last = aligned[i+1]
        for t in range(stop, min(stop+4, last)):
            if scores[t][following] >= 0.32 and not _closeup(frames[t]):
                aligned[i] = (0, start, t)
                aligned[i+1] = (following, t, last)
                break
    return aligned, _layout(aligned, frames)

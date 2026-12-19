"""Local Apple Silicon ASR engine powered by mlx-whisper (lazy-loaded, optional).

Two modes:
1. Direct transcription (`transcribe_media`): for videos without existing copywriting.
2. Forced timestamp alignment (`align_chunks_to_asr`): keeps the user's exact
   copywriting & translated English text 100% untouched, only snapping each
   sentence's start/end timestamps to actual voice onset/offset in the audio.
"""

from __future__ import annotations

import asyncio
import difflib
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from transports.media_pool import NonRetryableTransportError, resolve_media_binary

DEFAULT_MLX_WHISPER_MODEL = os.environ.get(
    "FVIDEO_MLX_WHISPER_MODEL",
    "mlx-community/whisper-large-v3-turbo",
)

_NORM_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]")
_asr_slot = asyncio.Lock()


def _normalize_for_match(text: str) -> str:
    """Normalize text for alignment (strip punctuation/spaces, lowercase, simplify Chinese)."""
    s = _NORM_RE.sub("", text or "").lower()
    try:
        import zhconv

        s = zhconv.convert(s, "zh-cn")
    except Exception:
        pass
    return s


def is_mlx_whisper_available() -> bool:
    return importlib.util.find_spec("mlx_whisper") is not None


def _cached_whisper_path() -> Path | None:
    """Resolve an installed model without a network lookup or a first-use download."""
    model = Path(DEFAULT_MLX_WHISPER_MODEL).expanduser()
    if not model.is_dir():
        from huggingface_hub import try_to_load_from_cache

        config = try_to_load_from_cache(DEFAULT_MLX_WHISPER_MODEL, "config.json")
        if not isinstance(config, str):
            return None
        model = Path(config).parent
    if (model / "config.json").is_file() and any(
        (model / name).is_file() for name in ("weights.safetensors", "weights.npz")
    ):
        return model
    return None


async def detect_local_speech(media_path: str | Path) -> dict[str, Any]:
    """Detect the spoken language without priming the recognizer with the expected script."""
    try:
        if not is_mlx_whisper_available() or not (model := _cached_whisper_path()):
            return {"unavailable": "no_local_model"}
        return await transcribe_media(media_path, language=None, initial_prompt=None, model_repo=str(model))
    except Exception as exc:
        # A failed optional check must never trigger a second video generation.
        return {"unavailable": type(exc).__name__}


async def _extract_16k_wav(media_path: Path, wav_path: Path, timeout_sec: float = 120.0) -> None:
    ffmpeg = resolve_media_binary("ffmpeg")
    proc = await asyncio.create_subprocess_exec(
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(media_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(wav_path),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except TimeoutError as exc:
        proc.kill()
        raise NonRetryableTransportError("FFmpeg audio extraction timed out for ASR") from exc
    if proc.returncode != 0 or not wav_path.is_file() or wav_path.stat().st_size == 0:
        raise NonRetryableTransportError(
            f"FFmpeg audio extraction failed for ASR: {err.decode(errors='ignore')[-300:]}"
        )


def _run_mlx_whisper_sync(
    wav_path: str,
    *,
    language: str | None = None,
    initial_prompt: str | None = None,
    model_repo: str = DEFAULT_MLX_WHISPER_MODEL,
) -> dict[str, Any]:
    try:
        import mlx_whisper
    except ImportError as exc:
        raise NonRetryableTransportError(
            "mlx-whisper 未安装，请运行: uv pip install --python .venv-platform/bin/python mlx-whisper"
        ) from exc

    kwargs: dict[str, Any] = {
        "path_or_hf_repo": model_repo,
        "word_timestamps": True,
        "condition_on_previous_text": True,
        "verbose": False,
    }
    if language:
        kwargs["language"] = language
    if initial_prompt:
        kwargs["initial_prompt"] = initial_prompt[:220]

    raw = mlx_whisper.transcribe(wav_path, **kwargs)
    segments: list[dict[str, Any]] = []
    words: list[dict[str, Any]] = []
    for seg in raw.get("segments") or []:
        seg_text = str(seg.get("text") or "").strip()
        seg_start = float(seg.get("start") or 0.0)
        seg_end = float(seg.get("end") or seg_start)
        if seg_text:
            segments.append({"start": seg_start, "end": max(seg_start, seg_end), "text": seg_text})
        for w in seg.get("words") or []:
            wt = str(w.get("word") or "").strip()
            ws = float(w.get("start") or seg_start)
            we = float(w.get("end") or max(ws, seg_end))
            if wt:
                words.append({"start": ws, "end": max(ws, we), "word": wt})

    return {
        "engine": "mlx-whisper",
        "model": model_repo,
        "language": str(raw.get("language") or language or ""),
        "text": str(raw.get("text") or "").strip(),
        "segments": segments,
        "words": words,
    }


async def transcribe_media(
    media_path: str | Path,
    *,
    language: str | None = "zh",
    initial_prompt: str | None = None,
    model_repo: str = DEFAULT_MLX_WHISPER_MODEL,
) -> dict[str, Any]:
    """Extract 16 kHz mono WAV and run local mlx-whisper transcription with word timestamps."""
    src = Path(media_path)
    if not src.is_file():
        raise NonRetryableTransportError(f"ASR source media not found: {src}")

    with tempfile.TemporaryDirectory(prefix="fvideo_asr_") as tmp_dir:
        wav_path = Path(tmp_dir) / "audio_16k.wav"
        await _extract_16k_wav(src, wav_path)
        # Metal inference can fault in native code. Give each job a separate
        # address space and limit simultaneous model loads on the same GPU.
        async with _asr_slot:
            result_path = Path(tmp_dir) / "result.json"
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "transports.asr_engine", str(wav_path), str(result_path),
                cwd=Path(__file__).resolve().parents[1],
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            options = dict(language=language, initial_prompt=initial_prompt, model_repo=model_repo)
            try:
                _, err = await proc.communicate(json.dumps(options).encode())
            finally:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    await proc.wait()
            if proc.returncode != 0:
                raise NonRetryableTransportError(
                    f"字幕识别进程退出（{proc.returncode}） {err.decode(errors='replace')[-300:].strip()}"
                )
            return json.loads(result_path.read_text(encoding="utf-8"))


def _expand_asr_char_timeline(asr_result: dict[str, Any]) -> list[tuple[str, float, float]]:
    """Build a per-character timeline [(norm_char, start_sec, end_sec), ...] from ASR words/segments."""
    timeline: list[tuple[str, float, float]] = []
    words = asr_result.get("words") or []
    items = (
        [(str(w.get("word") or ""), float(w.get("start") or 0.0), float(w.get("end") or 0.0)) for w in words]
        if words
        else [
            (str(s.get("text") or ""), float(s.get("start") or 0.0), float(s.get("end") or 0.0))
            for s in (asr_result.get("segments") or [])
        ]
    )
    for raw_tok, t0, t1 in items:
        norm = _normalize_for_match(raw_tok)
        if not norm:
            continue
        span = max(0.02, t1 - t0)
        n = len(norm)
        for i, ch in enumerate(norm):
            cs = t0 + span * (i / n)
            ce = t0 + span * ((i + 1) / n)
            timeline.append((ch, cs, ce))
    return timeline


def align_chunks_to_asr(
    chunks: list[str],
    asr_result: dict[str, Any],
    duration_sec: float,
    *,
    min_match_ratio: float = 0.25,
) -> list[tuple[float, float, str]] | None:
    """Snap user copywriting chunks to real ASR speech timestamps without changing text.

    Returns `[(start_sec, end_sec, original_chunk_text), ...]` or `None` if speech
    is absent / match confidence is below `min_match_ratio` (caller falls back cleanly).
    """
    if not chunks:
        return None
    asr_chars = _expand_asr_char_timeline(asr_result)
    if not asr_chars:
        return None

    asr_str = "".join(c for c, _, _ in asr_chars)

    # Flatten normalized target chunks while keeping [start_idx, end_idx) per chunk
    chunk_spans: list[tuple[int, int]] = []
    target_chars: list[str] = []
    for chunk in chunks:
        norm = _normalize_for_match(chunk)
        s_idx = len(target_chars)
        target_chars.extend(norm)
        e_idx = len(target_chars)
        chunk_spans.append((s_idx, e_idx))

    target_str = "".join(target_chars)
    if not target_str:
        return None

    matcher = difflib.SequenceMatcher(None, target_str, asr_str, autojunk=False)
    if matcher.ratio() < min_match_ratio:
        return None

    # Map each matched target character index -> (start_sec, end_sec)
    char_times: list[tuple[float, float] | None] = [None] * len(target_str)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                _, ts, te = asr_chars[j1 + offset]
                char_times[i1 + offset] = (ts, te)
        elif tag == "replace" and (i2 - i1) > 0 and (j2 - j1) > 0:
            # Interpolate replaced span across the corresponding ASR time window
            t_start = asr_chars[j1][1]
            t_end = asr_chars[j2 - 1][2]
            span = max(0.04, t_end - t_start)
            n = i2 - i1
            for offset in range(n):
                cs = t_start + span * (offset / n)
                ce = t_start + span * ((offset + 1) / n)
                char_times[i1 + offset] = (cs, ce)

    speech_start = asr_chars[0][1]
    speech_end = min(duration_sec, asr_chars[-1][2])

    # Collect raw [t0, t1] per chunk
    raw_bounds: list[tuple[float | None, float | None]] = []
    for s_idx, e_idx in chunk_spans:
        matched = [char_times[k] for k in range(s_idx, e_idx) if char_times[k] is not None]
        if matched:
            raw_bounds.append((matched[0][0], matched[-1][1]))
        else:
            raw_bounds.append((None, None))

    # Fill any unmatched chunks by linear interpolation between neighboring anchors
    n_chunks = len(chunks)
    resolved: list[tuple[float, float]] = [(0.0, 0.0)] * n_chunks
    for idx in range(n_chunks):
        t0, t1 = raw_bounds[idx]
        if t0 is not None and t1 is not None:
            resolved[idx] = (max(0.0, t0), min(duration_sec, max(t0 + 0.25, t1)))
            continue
        # Find nearest previous end and next start
        prev_end = speech_start
        prev_i = -1
        for p in range(idx - 1, -1, -1):
            if raw_bounds[p][1] is not None:
                prev_end = raw_bounds[p][1]  # type: ignore[assignment]
                prev_i = p
                break
        next_start = speech_end
        next_i = n_chunks
        for q in range(idx + 1, n_chunks):
            if raw_bounds[q][0] is not None:
                next_start = raw_bounds[q][0]  # type: ignore[assignment]
                next_i = q
                break
        gap_slots = max(1, next_i - prev_i - 1)
        pos = idx - prev_i - 1
        gap_dur = max(0.35 * gap_slots, next_start - prev_end)
        est_t0 = prev_end + gap_dur * (pos / gap_slots)
        est_t1 = prev_end + gap_dur * ((pos + 1) / gap_slots)
        resolved[idx] = (max(0.0, est_t0), min(duration_sec, max(est_t0 + 0.25, est_t1)))

    # Enforce strict monotonic non-overlapping timeline
    final: list[tuple[float, float, str]] = []
    prev_t1 = 0.0
    for idx, (t0, t1) in enumerate(resolved):
        t0 = max(prev_t1, t0)
        t1 = min(duration_sec, max(t0 + 0.28, t1))
        if t1 > duration_sec:
            t1 = duration_sec
        if t0 >= t1:
            t0 = max(0.0, t1 - 0.25)
        prev_t1 = t1
        final.append((round(t0, 3), round(t1, 3), chunks[idx]))
    return final


if __name__ == "__main__":
    wav_file, result_file = sys.argv[1:]
    result = _run_mlx_whisper_sync(wav_file, **json.load(sys.stdin))
    Path(result_file).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")

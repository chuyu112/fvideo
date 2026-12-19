"""Shared budget for ordinary showroom speech, including the spoken brand ending."""

TARGET_RATE = 4.2


def speech_seconds(duration: int, pace: str = "standard") -> int:
    """The 26-second expanded script uses the full clip at five characters per second."""
    return duration if pace == "more" and duration == 26 else duration - 1


def spoken_range(seconds: int) -> tuple[int, int]:
    spoken = max(1, seconds - 1)  # last second is a silent hold
    return 4 * spoken, round(4.3 * spoken)


def spoken_limit(seconds: int, pace: str = "standard") -> int:
    # The separate micro-spot format needs its complete opening and, from 7s, a slogan.
    if seconds <= 8:
        return max(0, seconds - 1) * 6 + 2
    return speech_budget(speech_seconds(seconds, pace), pace, seconds)


def speech_budget(spoken_seconds: float, pace: str, duration: int | None = None) -> int:
    """Only count time with dialogue. The denser mode already includes its margin."""
    return round(spoken_seconds * speech_ceiling(pace, duration)) + (0 if pace == "more" else 2)


def speech_rate(pace: str = "standard", duration: int | None = None) -> float:
    return {"more": 5.0 if duration == 26 else 5.32, "shorter": 4.8}.get(pace, TARGET_RATE)


def speech_ceiling(pace: str = "standard", duration: int | None = None) -> float:
    return {"more": 5.0 if duration == 26 else 5.6, "shorter": 4.8}.get(pace, 4.3)


def speech_range_label(pace: str = "standard", duration: int | None = None) -> str:
    if pace == "more":
        target, ceiling = speech_rate(pace, duration), speech_ceiling(pace, duration)
        return f"{target:g}" if target == ceiling else f"{target:g}～{ceiling:g}"
    return "4.6～4.8" if pace == "shorter" else "4～4.3"

"""Shared budget for ordinary showroom speech, including the spoken brand ending."""

TARGET_RATE = 4.2


def spoken_range(seconds: int) -> tuple[int, int]:
    spoken = max(1, seconds - 1)  # last second is a silent hold
    return 4 * spoken, round(4.3 * spoken)


def spoken_limit(seconds: int, pace: str = "standard") -> int:
    # The separate micro-spot format needs its complete opening and, from 7s, a slogan.
    if seconds <= 8:
        return max(0, seconds - 1) * 6 + 2
    return speech_budget(seconds - 1, pace)


def speech_budget(spoken_seconds: float, pace: str) -> int:
    """Only count time with dialogue. The denser mode already includes its margin."""
    return round(spoken_seconds * speech_ceiling(pace)) + (0 if pace == "more" else 2)


def speech_rate(pace: str = "standard") -> float:
    return {"more": 5.32, "shorter": 4.8}.get(pace, TARGET_RATE)


def speech_ceiling(pace: str = "standard") -> float:
    return {"more": 5.6, "shorter": 4.8}.get(pace, 4.3)


def speech_range_label(pace: str = "standard") -> str:
    return {"more": "5.32～5.6", "shorter": "4.6～4.8"}.get(pace, "4～4.3")

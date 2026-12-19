"""One Studio speech budget. Count spoken characters, including the brand ending."""

TARGET_RATE = 5


def spoken_limit(seconds: int) -> int:
    return seconds * TARGET_RATE


def minimum_seconds(characters: int) -> int:
    return (characters + TARGET_RATE - 1) // TARGET_RATE


def spoken_range(seconds: int) -> tuple[int, int]:
    # Allow a partial last second.
    return spoken_limit(seconds - 1) + 1, spoken_limit(seconds)

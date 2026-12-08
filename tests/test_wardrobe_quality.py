from collections import Counter
from pathlib import Path

import pytest

from workflows import shihuaji_assets, wardrobe_quality


@pytest.mark.parametrize(
    ("face", "fit", "expected"),
    [(59, 100, 0), (100, 59, 0), (59, None, 0), (60, 100, 1), (100, 79, 1),
     (80, 80, 3), (97, 90, 3), (None, 95, 1)],
)
def test_two_scores_use_the_lower_valid_dimension(face: int | None, fit: int | None, expected: int) -> None:
    assert wardrobe_quality.recommendation_weight({"faceRestoration": face, "outfitFit": fit}) == expected


def test_blocked_reference_cannot_reenter_as_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    blocked = tmp_path / "blocked.png"
    reduced = tmp_path / "reduced.png"
    normal = tmp_path / "normal.png"
    ratings = {}
    for image, score in [(blocked, 59), (reduced, 60), (normal, 80)]:
        image.write_bytes(image.name.encode())
        ratings[str(image)] = {
            "faceRestoration": 100, "outfitFit": score, "imageSignature": wardrobe_quality._signature(image),
        }
    monkeypatch.setattr(shihuaji_assets, "load_ratings", lambda: ratings)
    items = shihuaji_assets.normalize_wardrobe_items([str(blocked), str(reduced), str(normal)])
    assert [item["path"] for item in items] == [str(reduced), str(normal)]
    assert shihuaji_assets.normalize_wardrobe_items([], fallback_protagonist_path=str(blocked)) == []
    picked = shihuaji_assets.select_wardrobe_outfits(items, 8)
    assert Counter(row["path"] for row in picked) == {str(reduced): 2, str(normal): 6}

    blocked.write_bytes(b"replacement image")
    assert wardrobe_quality.rating_for_path(blocked, ratings) is None

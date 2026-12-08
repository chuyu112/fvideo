import json

from workflows import product_showcase_library as library


def test_storyboards_use_complete_curated_library_and_scope_designs_to_guanyin(tmp_path, monkeypatch):
    path = tmp_path / "storyboard_prompts.json"
    monkeypatch.setattr(library, "CURATED_SHOWCASE_PROMPTS_PATH", path)
    rows = []
    for number in range(1, 201):
        sid = f"ps_{number:03d}"
        image = tmp_path / f"{sid}.png"
        image.write_bytes(b"reference")
        is_design = number == 200
        rows.append(
            {
                "id": sid,
                "category": "macro_single",
                "title_zh": "净瓶观音" if is_design else "翡翠手镯",
                "t2v_prompt_zh": "净瓶观音的雕件微距。" if is_design else "微距缓推翡翠手镯。",
                "reference_group": "ai_guanyin_design" if is_design else "cleaned_original",
                "reference_file": image.name,
            }
        )
    path.write_text(json.dumps({"total_templates": 200, "prompts": rows}), encoding="utf-8")

    assert len(library.load_active_showcase_prompt_library()["prompts"]) == 200
    excluded = {row["id"] for row in rows[:-1]}
    selected = library.select_showcase_shots(
        count=1, focus_category="觀音", exclude_ids=excluded, record_usage=False,
    )
    assert [row["id"] for row in selected] == ["ps_200"]
    assert "AI造型参考" in library.format_showcase_shots_for_prompt(selected)
    assert not library.select_showcase_shots(
        count=1, focus_category="手镯", exclude_ids=excluded, record_usage=False,
    )
    (tmp_path / "ps_200.png").unlink()
    assert library.load_active_showcase_prompt_library() == library.load_showcase_prompt_library()

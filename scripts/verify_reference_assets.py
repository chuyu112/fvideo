"""Check the image library with the same loaders used by FVideo, without starting production."""

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workflows.clean_script_engine import load_showcase_reference_200  # noqa: E402
from workflows.product_showcase_library import load_active_showcase_prompt_library  # noqa: E402
from workflows.region_agents import CORE_REGION_AGENTS  # noqa: E402


def verify() -> str:
    refs = load_showcase_reference_200()
    files = {row["id"]: Path(row["path"]) for row in refs}
    if len(refs) != 200 or len(files) != 200:
        raise ValueError(f"应有 200 张货品图，实际读取 {len(files)} 个货品编号，请检查 index.json 与 PNG 文件")
    hashes = set()
    for row in refs:
        path = files[row["id"]]
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != row["sha256"] or digest in hashes:
            raise ValueError(f"货品图内容与索引不符或重复，请检查 {path.name}")
        hashes.add(digest)

    shots = load_active_showcase_prompt_library()["prompts"]
    expected = {key: path.name for key, path in files.items()}
    if len(shots) != len(files) or {row["id"]: row.get("reference_file") for row in shots} != expected:
        raise ValueError("货品图与配套分镜未能一一匹配，请检查 storyboard_prompts.json")

    for region, agent in CORE_REGION_AGENTS.items():
        scenes = agent.pick_scene_references(root=ROOT)
        for slot, label in (("storefront", "门头"), ("lobby", "展厅")):
            if slot not in scenes or not Path(scenes[slot]).is_file():
                raise ValueError(f"请检查 {region} 的{label}图及 region_packs.json")
    return f"已核对 {len(files)} 张货品图、{len(shots)} 条配套分镜和 {len(CORE_REGION_AGENTS)} 个地区的门头与展厅。"


if __name__ == "__main__":
    try:
        print(verify())
    except (OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"参考图库核对失败，{exc}") from exc

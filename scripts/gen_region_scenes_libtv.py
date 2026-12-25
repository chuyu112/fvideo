"""Batch-generate per-region storefront/showroom scene images with LibTV General Image 3 (Nano Banana 3).

Uses the official LibTV CLI only. Brand logo lockup is attached as the image reference.
Usage: .venv-platform/bin/python scripts/gen_region_scenes_libtv.py [region_id ...]
Outputs to assets_library/region_scenes/<rid>/ and updates assets_library/region_packs.json.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins.custom.libtv_cli import (  # noqa: E402
    _extract_downloaded_images,
    build_image_node_args,
    run_libtv_cli,
)
from workflows.region_agents import load_region_packs, save_region_packs  # noqa: E402

LOGO = ROOT / "assets_library/refs/brand_logo_lockup.jpg"
OUT = ROOT / "assets_library/region_scenes"
WORK = ROOT / "workspace/fvideo_app/libtv_work/region_scenes"
MODEL = "general_3"

PRE = (
    "Using the exact brand logo and lettering from the attached reference image (3-petal open-line gold lotus "
    "emblem plus sculpted gold \"拾花集珠宝\" with \"Shi Hua Ji Jewelry\" underneath), create an ultra-photorealistic "
    "16:9 {kind} photograph, no people at all, prestigious luxury commercial district, NOT a narrow alley or old "
    "shophouse. "
)
SHOW_TAIL = (
    " Museum-grade glass jewelry cases with fine green jadeite, a private VIP lounge corner, and the exact gold "
    "lotus + 拾花集珠宝 / Shi Hua Ji Jewelry lockup mounted crisply on the main feature wall."
)

REGIONS: dict[str, tuple[str, str]] = {
    "my": (
        "Kuala Lumpur KLCC / Bukit Bintang tropical luxury mall-front flagship boutique with a champagne-gold bronze "
        "lattice screen facade, Petronas Towers visible in the distance, bright tropical daylight.",
        "Bright double-height Kuala Lumpur luxury jadeite showroom, pale travertine and brass, floor-to-ceiling windows "
        "with tropical greenery and skyscrapers.",
    ),
    "th": (
        "Bangkok Siam / Chidlom luxury boulevard flagship boutique, elegant Thai-contemporary dark teak and champagne "
        "gold portal facade, BTS skytrain faintly visible far away.",
        "Opulent warm gold-and-teak Bangkok jadeite showroom lounge with Chao Phraya riverside skyline windows.",
    ),
    "vn": (
        "Ho Chi Minh City District 1 grand French-colonial cream-stone luxury facade with tall arched windows on a wide "
        "tree-lined boulevard.",
        "Refined French-Indochine marble and dark-wood jadeite salon in Ho Chi Minh City.",
    ),
    "us": (
        "New York Fifth Avenue / Madison Avenue limestone Beaux-Arts luxury flagship boutique with black bronze frames.",
        "Manhattan high-floor jadeite salon with Central Park and skyline view, old-money walnut and marble.",
    ),
    "ca": (
        "Vancouver Alberni / Robson luxury street West-Coast modern boutique in glass, cedar and grey stone, harbour and "
        "mountains behind.",
        "Bright cedar-and-stone Vancouver jadeite gallery salon with harbour and mountain windows.",
    ),
    "au": (
        "Sydney Martin Place heritage sandstone luxury frontage with modern bronze glazing under a clear Sydney sky.",
        "Airy coastal-luxury Sydney jadeite salon with a glimpse of the Harbour Bridge, light oak and marble.",
    ),
    "nz": (
        "Auckland Britomart / Queen Street minimalist concrete and timber luxury pavilion, harbour and Sky Tower far away.",
        "Calm Nordic-meets-Pacific timber and stone Auckland jadeite salon with harbour view.",
    ),
    "uk": (
        "London Mayfair / Bond Street classic Portland-stone Georgian luxury frontage with black lacquer and brass.",
        "Mayfair townhouse drawing-room style jadeite salon, herringbone floor, rich marble details.",
    ),
    "jp": (
        "Tokyo Ginza / Omotesando architect-designed minimalist facade (perforated metal screen or calm glass box).",
        "Serene Japanese quiet-luxury jadeite salon, pale oak, stone and shoji-inspired light screens, Ginza skyline.",
    ),
    "global": (
        "International prestigious metropolis flagship boutique with curved polished stone and a gold-bronze canopy.",
        "Grand double-height marble jadeite salon with a city skyline view.",
    ),
}


async def _gen_one(sem: asyncio.Semaphore, project_id: str, logo_key: str, rid: str, slot: str, prompt: str) -> str:
    async with sem:
        name = f"{rid}_{slot}-{uuid.uuid4().hex[:4]}"
        args = build_image_node_args(
            model_id=MODEL, prompt=prompt, project_id=project_id, node_name=name,
            ratio="16:9", quality="2K", count=1, ref_node_keys=[logo_key],
        )
        created = await run_libtv_cli(args, cwd=WORK, expect_json=True, timeout_sec=90)
        node = str(created.get("newNodeKey") or "")
        if not node:
            raise RuntimeError(f"{rid}/{slot}: no node key")
        await run_libtv_cli(["node", node, "-p", project_id, "--run"], cwd=WORK, expect_json=True, timeout_sec=420)
        dl = WORK / f"dl_{rid}_{slot}"
        dl.mkdir(parents=True, exist_ok=True)
        await run_libtv_cli(["download", "-n", node, "-p", project_id, "-o", str(dl)], cwd=WORK, expect_json=False, timeout_sec=240)
        imgs = _extract_downloaded_images(dl)
        if not imgs:
            raise RuntimeError(f"{rid}/{slot}: nothing downloaded")
        dest_dir = OUT / rid
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / f"{slot}_{rid}_nb3.png"
        shutil.copy2(imgs[0], dest)
        print(f"OK {rid}/{slot} -> {dest}", flush=True)
        return str(dest)


async def main(ids: list[str]) -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    created = await run_libtv_cli(["project", "create", "FVideo Region Scenes NB3"], cwd=WORK, expect_json=True, timeout_sec=60)
    project_id = str((created.get("projectMeta") or {}).get("uuid") or "")
    up = await run_libtv_cli(
        ["upload", "brand-logo", "-p", project_id, "-f", str(LOGO), "-t", "image"],
        cwd=WORK, expect_json=True, timeout_sec=120,
    )
    logo_key = str(up.get("nodeKey") or "")
    print("project", project_id, "logo node", logo_key, flush=True)
    sem = asyncio.Semaphore(3)
    jobs, meta = [], []
    for rid in ids:
        sf, sr = REGIONS[rid]
        jobs.append(_gen_one(sem, project_id, logo_key, rid, "storefront", PRE.format(kind="architectural") + sf))
        meta.append((rid, "storefront"))
        jobs.append(_gen_one(sem, project_id, logo_key, rid, "showroom", PRE.format(kind="interior architectural") + sr + SHOW_TAIL))
        meta.append((rid, "showroom"))
    results = await asyncio.gather(*jobs, return_exceptions=True)
    packs = load_region_packs()
    for (rid, slot), res in zip(meta, results):
        if isinstance(res, Exception):
            print(f"FAIL {rid}/{slot}: {res}", flush=True)
            continue
        packs[rid]["scenes"][slot] = [str(Path(res).relative_to(ROOT))]
    save_region_packs(packs)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or list(REGIONS)))

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Literal

from copy_brain.models import ReferenceBundle

VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".m4v", ".webm"})
IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})

_SHOT_SUFFIX_RE = re.compile(
    r"(?:[_-]?(?:comment|comments|reply|replies|shot|screen|screenshot|img|pic|p))?[_-]?\d+$",
    re.IGNORECASE,
)


def _strip_screenshot_suffix(stem: str) -> str:
    stripped = _SHOT_SUFFIX_RE.sub("", stem).strip("_- ")
    return stripped or stem


def _compute_bundle_hash(video_path: Path | None, screenshots: list[Path]) -> str:
    hasher = hashlib.sha256()
    if video_path is not None:
        with video_path.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                hasher.update(chunk)
    for shot in sorted(screenshots, key=lambda p: p.name):
        if video_path is not None:
            hasher.update(b"\x00")
        with shot.open("rb") as f:
            while chunk := f.read(1024 * 1024):
                hasher.update(chunk)
    return hasher.hexdigest()


class LocalFolderSource:
    """
    Recursively scans a local inbox directory, groups companion comment screenshots
    with their parent video (or into screenshot-only bundles), infers `region_hint`
    from top-level subfolder names, and computes deterministic SHA-256 hashes.
    """

    def __init__(
        self,
        root_dir: str | Path,
        *,
        source_type: Literal["local", "gdrive"] = "local",
        exclude_dirs: tuple[str, ...] = ("gdrive_mirror",),
    ) -> None:
        self.root_dir = Path(root_dir)
        self.source_type: Literal["local", "gdrive"] = source_type
        self.exclude_dirs = set(exclude_dirs)

    def _infer_region_hint(self, anchor_path: Path) -> str:
        try:
            rel = anchor_path.relative_to(self.root_dir)
        except ValueError:
            return ""
        if len(rel.parts) >= 2:
            return rel.parts[0]
        return ""

    def _make_bundle(
        self,
        dir_path: Path,
        bundle_stem: str,
        video: Path | None,
        screenshots: list[Path],
    ) -> ReferenceBundle:
        sorted_shots = sorted(screenshots, key=lambda p: p.name)
        anchor = video if video is not None else sorted_shots[0]
        file_hash = _compute_bundle_hash(video, sorted_shots)
        region_hint = self._infer_region_hint(anchor)
        try:
            rel_dir = dir_path.relative_to(self.root_dir).as_posix()
        except ValueError:
            rel_dir = dir_path.name
        prefix = "" if rel_dir in ("", ".") else f"{rel_dir}/"
        bundle_id = f"{self.source_type}:{prefix}{bundle_stem}:{file_hash[:12]}"
        source_uri = str(video if video is not None else dir_path)
        return ReferenceBundle(
            bundle_id=bundle_id,
            file_hash=file_hash,
            source_type=self.source_type,
            source_uri=source_uri,
            video_path=str(video) if video is not None else None,
            comment_screenshots=[str(s) for s in sorted_shots],
            region_hint=region_hint,
        )

    def _group_directory(self, dir_path: Path) -> list[ReferenceBundle]:
        entries = sorted(
            (p for p in dir_path.iterdir() if p.is_file() and not p.name.startswith(".")),
            key=lambda p: p.name,
        )
        videos = [p for p in entries if p.suffix.lower() in VIDEO_EXTENSIONS]
        images = [p for p in entries if p.suffix.lower() in IMAGE_EXTENSIONS]
        if not videos and not images:
            return []

        subdirs = [
            p
            for p in dir_path.iterdir()
            if p.is_dir() and not p.name.startswith(".") and p.name not in self.exclude_dirs
        ]

        bundles: list[ReferenceBundle] = []

        if len(videos) == 1 and dir_path != self.root_dir and not subdirs:
            # Dedicated bundle subfolder or single-video region folder: pair all screenshots with this video
            vid = videos[0]
            bundles.append(self._make_bundle(dir_path, vid.stem, vid, images))
            return bundles

        matched_images: set[Path] = set()
        for vid in videos:
            vid_stem = vid.stem
            companions = [
                img
                for img in images
                if img not in matched_images
                and (
                    img.stem == vid_stem
                    or img.stem.startswith(f"{vid_stem}_")
                    or img.stem.startswith(f"{vid_stem}-")
                )
            ]
            matched_images.update(companions)
            bundles.append(self._make_bundle(dir_path, vid_stem, vid, companions))

        leftover_images = [img for img in images if img not in matched_images]
        if leftover_images:
            try:
                rel_depth = len(dir_path.relative_to(self.root_dir).parts)
            except ValueError:
                rel_depth = 0

            if rel_depth >= 2 and not videos and not subdirs:
                # Dedicated screenshot-only bundle folder (e.g. inbox_refs/台湾/case_shots/)
                bundles.append(self._make_bundle(dir_path, dir_path.name, None, leftover_images))
            else:
                groups: dict[str, list[Path]] = {}
                for img in leftover_images:
                    base = _strip_screenshot_suffix(img.stem)
                    groups.setdefault(base, []).append(img)
                for base_stem, group_imgs in sorted(groups.items()):
                    bundles.append(self._make_bundle(dir_path, base_stem, None, group_imgs))

        return bundles

    def discover_sync(self) -> list[ReferenceBundle]:
        if not self.root_dir.exists() or not self.root_dir.is_dir():
            return []

        bundles: list[ReferenceBundle] = []
        queue: list[Path] = [self.root_dir]
        while queue:
            cur = queue.pop(0)
            bundles.extend(self._group_directory(cur))
            children = sorted(
                (
                    p
                    for p in cur.iterdir()
                    if p.is_dir() and not p.name.startswith(".") and p.name not in self.exclude_dirs
                ),
                key=lambda p: p.name,
            )
            queue.extend(children)
        return bundles

    async def discover(self) -> list[ReferenceBundle]:
        return self.discover_sync()

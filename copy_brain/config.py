from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

EvolutionMode = Literal["approval", "hybrid", "auto"]


class CopyBrainConfig(BaseModel):
    """Runtime configuration for CopyBrain storage, workspaces, sources, and evolution."""

    db_path: Path = Path("data/copy_brain.db")
    workspace_dir: Path = Path("workspace/copy_brain")
    inbox_refs_dir: Path | None = None
    gdrive_mirror_dir: Path | None = None
    metrics_inbox_dir: Path | None = None
    brand_guardrails_path: Path | None = None
    playbook_path: Path | None = None
    playbook_versions_dir: Path | None = None

    evolution_mode: EvolutionMode = "approval"
    explore_ratio: float = Field(default=0.25, ge=0.0, le=1.0)
    watch_interval_sec: int = Field(default=600, ge=10)
    playbook_max_chars: int = Field(default=4000, ge=500)
    min_new_metrics_for_reflection: int = Field(default=5, ge=1)
    auto_min_samples: int = Field(default=10, ge=1)
    max_writer_tool_turns: int = Field(default=6, ge=1)
    max_revision_rounds: int = Field(default=2, ge=0)
    skeletons_path: Path = Path("assets_library/skeletons.json")

    gdrive_remote: str = Field(default_factory=lambda: os.environ.get("FVIDEO_GDRIVE_REMOTE", "").strip())
    gdrive_folder_id: str = Field(default_factory=lambda: os.environ.get("FVIDEO_GDRIVE_FOLDER_ID", "").strip())

    @model_validator(mode="after")
    def _populate_derived_paths(self) -> CopyBrainConfig:
        ws = Path(self.workspace_dir)
        self.workspace_dir = ws
        self.db_path = Path(self.db_path)
        self.skeletons_path = Path(self.skeletons_path)

        if self.inbox_refs_dir is None:
            self.inbox_refs_dir = ws / "inbox_refs"
        else:
            self.inbox_refs_dir = Path(self.inbox_refs_dir)

        if self.gdrive_mirror_dir is None:
            self.gdrive_mirror_dir = self.inbox_refs_dir / "gdrive_mirror"
        else:
            self.gdrive_mirror_dir = Path(self.gdrive_mirror_dir)

        if self.metrics_inbox_dir is None:
            self.metrics_inbox_dir = ws / "metrics_inbox"
        else:
            self.metrics_inbox_dir = Path(self.metrics_inbox_dir)

        if self.brand_guardrails_path is None:
            self.brand_guardrails_path = ws / "brand_guardrails.yaml"
        else:
            self.brand_guardrails_path = Path(self.brand_guardrails_path)

        if self.playbook_path is None:
            self.playbook_path = ws / "PLAYBOOK.md"
        else:
            self.playbook_path = Path(self.playbook_path)

        if self.playbook_versions_dir is None:
            self.playbook_versions_dir = ws / "playbook_versions"
        else:
            self.playbook_versions_dir = Path(self.playbook_versions_dir)

        return self

    @property
    def inbox_refs(self) -> Path:
        assert self.inbox_refs_dir is not None
        return self.inbox_refs_dir

    @property
    def gdrive_mirror(self) -> Path:
        assert self.gdrive_mirror_dir is not None
        return self.gdrive_mirror_dir

    @property
    def metrics_inbox(self) -> Path:
        assert self.metrics_inbox_dir is not None
        return self.metrics_inbox_dir

    @property
    def brand_guardrails_file(self) -> Path:
        assert self.brand_guardrails_path is not None
        return self.brand_guardrails_path

    @property
    def playbook_file(self) -> Path:
        assert self.playbook_path is not None
        return self.playbook_path

    @property
    def playbook_versions(self) -> Path:
        assert self.playbook_versions_dir is not None
        return self.playbook_versions_dir

    def ensure_dirs(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.inbox_refs.mkdir(parents=True, exist_ok=True)
        self.gdrive_mirror.mkdir(parents=True, exist_ok=True)
        self.metrics_inbox.mkdir(parents=True, exist_ok=True)
        self.playbook_versions.mkdir(parents=True, exist_ok=True)

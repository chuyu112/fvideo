from __future__ import annotations

import asyncio
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


class SkillError(RuntimeError):
    """Base error for skill discovery, activation, or script execution."""


class SkillNotFoundError(SkillError, LookupError):
    """Raised when a requested skill or resource cannot be found."""


class SkillSecurityError(SkillError, PermissionError):
    """Raised when a skill resource or script path escapes the skill sandbox."""


@dataclass(frozen=True)
class SkillMetadata:
    """Stage 1 (Discovery): Lightweight catalog entry with minimal token footprint."""

    name: str
    description: str
    skill_dir: Path
    skill_file: Path
    tags: tuple[str, ...] = ()
    scripts: tuple[str, ...] = ()
    references: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    def to_catalog_line(self) -> str:
        return f"- {self.name}: {self.description}"


@dataclass(frozen=True)
class ActivatedSkill:
    """Stage 2 (Activate): Full SKILL.md instructions loaded on demand."""

    metadata: SkillMetadata
    instructions: str
    mtime: float

    def render_for_context(self) -> str:
        return (
            f"<skill name=\"{self.metadata.name}\">\n"
            f"{self.instructions.strip()}\n"
            f"</skill>"
        )


@dataclass(frozen=True)
class SkillExecResult:
    """Stage 3 (Exec): Structured result from executing a skill's bundled script."""

    skill_name: str
    script_name: str
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, Any], str]:
    """Parse optional YAML frontmatter delimited by `---` lines."""
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw_text

    end_idx: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        return {}, raw_text

    fm_text = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    parsed = yaml.safe_load(fm_text)
    if not isinstance(parsed, dict):
        return {}, body
    return parsed, body


def _extract_frontmatter_only(skill_file: Path, max_bytes: int = 8192) -> dict[str, Any]:
    """Read only the leading header slice during Discovery so large skill bodies stay unloaded."""
    with skill_file.open("r", encoding="utf-8") as fh:
        head = fh.read(max_bytes)
    fm, _ = _parse_frontmatter(head)
    return fm


class SkillLoader:
    """
    SKILL.md 渐进式三段加载器（Discovery / Activate / Exec）：
    1. Discovery: 仅扫描目录与 YAML Frontmatter，输出低 Token 技能目录。
    2. Activate : 按需加载完整 SKILL.md 正文及 references/ 附件，支持 mtime 变更自动热加载。
    3. Exec     : 在技能自有 scripts/ 沙箱内安全执行确定性脚本（严防路径穿越，强超时控制）。
    """

    def __init__(self, skills_dir: str | Path = "skills") -> None:
        self.skills_dir = Path(skills_dir)
        self._catalog: dict[str, SkillMetadata] = {}
        self._activated_cache: dict[str, ActivatedSkill] = {}

    # ---------- Stage 1: Discovery ----------
    def discover(self) -> list[SkillMetadata]:
        self._catalog.clear()
        if not self.skills_dir.exists():
            return []

        found: list[SkillMetadata] = []
        for entry in sorted(self.skills_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            skill_file = entry / "SKILL.md"
            if not skill_file.is_file():
                continue

            fm = _extract_frontmatter_only(skill_file)
            name = str(fm.get("name") or entry.name).strip()
            description = str(fm.get("description") or f"Skill {name}").strip()
            raw_tags = fm.get("tags") or []
            tags = tuple(str(t) for t in raw_tags) if isinstance(raw_tags, list) else ()

            scripts_dir = entry / "scripts"
            scripts = (
                tuple(sorted(p.name for p in scripts_dir.iterdir() if p.is_file() and not p.name.startswith(".")))
                if scripts_dir.is_dir()
                else ()
            )

            refs_dir = entry / "references"
            references = (
                tuple(sorted(p.name for p in refs_dir.iterdir() if p.is_file() and not p.name.startswith(".")))
                if refs_dir.is_dir()
                else ()
            )

            extra = {k: v for k, v in fm.items() if k not in {"name", "description", "tags"}}
            meta = SkillMetadata(
                name=name,
                description=description,
                skill_dir=entry.resolve(),
                skill_file=skill_file.resolve(),
                tags=tags,
                scripts=scripts,
                references=references,
                extra=extra,
            )
            self._catalog[name] = meta
            found.append(meta)

        return found

    def build_discovery_prompt(self) -> str:
        """Build minimal-token skill catalog block for initial system prompt injection."""
        if not self._catalog:
            self.discover()
        if not self._catalog:
            return ""
        lines = [meta.to_catalog_line() for meta in self._catalog.values()]
        return "<available_skills>\n" + "\n".join(lines) + "\n</available_skills>"

    def get_metadata(self, skill_name: str) -> SkillMetadata:
        if skill_name not in self._catalog:
            self.discover()
        if skill_name not in self._catalog:
            raise SkillNotFoundError(f"未找到技能: {skill_name}")
        return self._catalog[skill_name]

    # ---------- Stage 2: Activate ----------
    def activate(self, skill_name: str) -> ActivatedSkill:
        meta = self.get_metadata(skill_name)
        mtime = meta.skill_file.stat().st_mtime
        cached = self._activated_cache.get(skill_name)
        if cached is not None and cached.mtime == mtime:
            return cached

        raw_text = meta.skill_file.read_text(encoding="utf-8")
        _, body = _parse_frontmatter(raw_text)
        activated = ActivatedSkill(metadata=meta, instructions=body, mtime=mtime)
        self._activated_cache[skill_name] = activated
        return activated

    def read_reference(self, skill_name: str, rel_path: str) -> str:
        """Safely read an auxiliary reference file inside <skill_dir>/references/."""
        meta = self.get_metadata(skill_name)
        refs_root = (meta.skill_dir / "references").resolve()
        target = (refs_root / rel_path).resolve()
        if not target.is_relative_to(refs_root):
            raise SkillSecurityError(f"拒绝越权访问技能参考路径: {rel_path}")
        if not target.is_file():
            raise SkillNotFoundError(f"技能 {skill_name} 缺少参考文件: {rel_path}")
        return target.read_text(encoding="utf-8")

    # ---------- Stage 3: Exec ----------
    async def execute_script(
        self,
        skill_name: str,
        script_name: str,
        args: list[str] | None = None,
        *,
        timeout_sec: float = 60.0,
        cwd: str | Path | None = None,
    ) -> SkillExecResult:
        """Execute a bundled script strictly within <skill_dir>/scripts/ with timeout isolation."""
        meta = self.get_metadata(skill_name)
        scripts_root = (meta.skill_dir / "scripts").resolve()
        target = (scripts_root / script_name).resolve()

        if not target.is_relative_to(scripts_root):
            raise SkillSecurityError(f"拒绝越权执行技能脚本路径: {script_name}")
        if not target.is_file():
            raise SkillNotFoundError(f"技能 {skill_name} 缺少脚本: {script_name}")

        cli_args = [str(a) for a in (args or [])]
        if target.suffix == ".py":
            cmd = [sys.executable, str(target), *cli_args]
        elif target.suffix == ".sh":
            cmd = ["/bin/bash", str(target), *cli_args]
        else:
            cmd = [str(target), *cli_args]

        t0 = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd or meta.skill_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        timed_out = False
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        except TimeoutError:
            timed_out = True
            proc.kill()
            stdout_b, stderr_b = await proc.communicate()

        duration_ms = int((time.monotonic() - t0) * 1000)
        return SkillExecResult(
            skill_name=skill_name,
            script_name=script_name,
            exit_code=-1 if timed_out else (proc.returncode if proc.returncode is not None else -1),
            stdout=stdout_b.decode("utf-8", errors="replace"),
            stderr=stderr_b.decode("utf-8", errors="replace"),
            duration_ms=duration_ms,
            timed_out=timed_out,
        )

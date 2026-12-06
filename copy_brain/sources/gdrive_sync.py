from __future__ import annotations

import asyncio
import inspect
import logging
import os
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path

from copy_brain.models import ReferenceBundle
from copy_brain.sources.local_folder import LocalFolderSource

logger = logging.getLogger(__name__)

RcloneRunner = Callable[[list[str]], Awaitable[tuple[int, str, str]] | tuple[int, str, str]]


async def _default_rclone_runner(cmd: list[str]) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout_b, stderr_b = await proc.communicate()
    return (
        int(proc.returncode or 0),
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b.decode("utf-8", errors="replace"),
    )


class GoogleDriveSource:
    """
    Google Drive reference source powered by `rclone copy <remote> <mirror_dir>`.
    Uses zero-plaintext-credential design (relies solely on rclone user config / env).
    No-ops gracefully when `FVIDEO_GDRIVE_REMOTE` is unset or `rclone` binary is absent.
    """

    source_type: str = "gdrive"

    def __init__(
        self,
        mirror_dir: str | Path,
        *,
        remote: str | None = None,
        rclone_bin: str = "rclone",
        runner: RcloneRunner | None = None,
    ) -> None:
        self.mirror_dir = Path(mirror_dir)
        self.remote = (remote if remote is not None else os.environ.get("FVIDEO_GDRIVE_REMOTE", "")).strip()
        self.rclone_bin = rclone_bin
        self.runner = runner

    async def sync(self) -> bool:
        """Run `rclone copy <remote> <mirror_dir>`. Returns True if sync ran and succeeded."""
        if not self.remote:
            return False

        runner = self.runner
        if runner is None:
            resolved = shutil.which(self.rclone_bin)
            if not resolved:
                logger.warning("rclone binary not found; skipping GoogleDriveSource sync")
                return False
            cmd = [resolved, "copy", self.remote, str(self.mirror_dir)]
            runner = _default_rclone_runner
        else:
            cmd = [self.rclone_bin, "copy", self.remote, str(self.mirror_dir)]

        self.mirror_dir.mkdir(parents=True, exist_ok=True)
        res = runner(cmd)
        if inspect.isawaitable(res):
            rc, _stdout, stderr = await res
        else:
            rc, _stdout, stderr = res

        if rc != 0:
            raise RuntimeError(f"rclone sync failed (exit={rc}): {stderr.strip()}")
        return True

    async def discover(self) -> list[ReferenceBundle]:
        if not self.remote:
            return []
        synced = await self.sync()
        if not synced:
            return []
        local = LocalFolderSource(
            self.mirror_dir,
            source_type="gdrive",
            exclude_dirs=(),
        )
        return await local.discover()

"""Offline fixtures used by Studio integration tests."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import AsyncMock

import pytest


@pytest.fixture(autouse=True)
def offline_pricing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep even simulated VIDEO_GENERATE calls off the user's LibTV account."""
    monkeypatch.setattr("server.libtv_pricing._account_info", AsyncMock(return_value={"activeAccount": {}}))
    monkeypatch.setattr("server.libtv_pricing._catalogs", {})
    monkeypatch.setattr("server.libtv_pricing._durations", {})
    monkeypatch.setattr("server.libtv_pricing._fetch_catalog", AsyncMock(side_effect=AssertionError("offline")))
    monkeypatch.setattr("server.libtv_pricing.run_libtv_cli", AsyncMock(side_effect=AssertionError("offline")))


@pytest.fixture
def offline_studio(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Do not probe accounts, load speech models or write Studio data during tests."""
    # Asset writers (e.g. wardrobe images) resolve from the project root,
    # while runs and outputs use FVIDEO_WORKSPACE.
    monkeypatch.setattr("server.studio_api._project_root", lambda: tmp_path)
    monkeypatch.setenv("FVIDEO_WORKSPACE", str(tmp_path / "workspace" / "fvideo_app"))
    monkeypatch.setenv("FVIDEO_DISABLE_COPY_BRAIN_TRACKER", "1")
    monkeypatch.setattr("transports.asr_engine.is_mlx_whisper_available", lambda: False)
    real_cli = AsyncMock(side_effect=AssertionError("Studio tests must explicitly register a simulated provider"))
    monkeypatch.setattr("transports.cli_runner.CliSubprocessProvider.invoke", real_cli)
    for provider in ("libtv", "jimeng"):
        monkeypatch.setattr(f"server.studio_api.check_{provider}_auth", AsyncMock(return_value={}))
    for provider in ("flova", "grok"):
        monkeypatch.setattr(f"server.studio_api.check_{provider}_auth", lambda: {})
    yield
    real_cli.assert_not_called()

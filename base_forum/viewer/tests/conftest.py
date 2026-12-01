"""Keep the viewer tests hermetic: they never read the developer's base_forum/.env.

The launch path reads settings from ENV_FILE (default base_forum/.env), which is git-ignored and absent in a
clean checkout. Point it at an empty file in the test's temporary folder instead.
"""
from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _no_developer_env_file(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path_factory.mktemp("env") / ".env"
    env_file.write_text("")
    monkeypatch.setenv("ENV_FILE", str(env_file))

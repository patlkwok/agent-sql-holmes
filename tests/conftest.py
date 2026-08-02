from __future__ import annotations

import os
import re
from pathlib import Path

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """Keep Windows test artifacts isolated by the account running pytest."""
    if config.option.basetemp is not None:
        return
    try:
        account = os.getlogin()
    except OSError:
        account = os.environ.get("USERNAME") or os.environ.get("USER") or "local"
    safe_account = re.sub(r"[^a-zA-Z0-9_.-]", "_", account)
    config.option.basetemp = Path.cwd() / f".pytest-tmp-{safe_account}"

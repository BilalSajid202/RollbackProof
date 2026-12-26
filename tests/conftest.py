import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture(autouse=True)
def private_home(tmp_path, monkeypatch):
    """Every test gets its own configuration and state directories."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.fixture
def config(private_home):
    root = private_home / ".config" / "rollbackproof"
    (root / "profiles").mkdir(parents=True)
    (root / "probes").mkdir()
    return root


@pytest.fixture
def project(tmp_path, config):
    from support import Project

    return lambda variant="additive", engine="sqlite": Project(tmp_path, config, variant, engine)

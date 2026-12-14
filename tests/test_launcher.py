"""Regression tests for launching the current workspace source."""

from __future__ import annotations

from pathlib import Path


def _launcher() -> str:
    repo_root = Path(__file__).resolve().parents[1]
    return (repo_root / "run.bat").read_text(encoding="utf-8")


def test_run_batch_prioritizes_workspace_source():
    launcher = _launcher()

    path_setup = 'set "PYTHONPATH=%ROOT%src;%PYTHONPATH%"'
    app_start = '"%PY%" -m civiltools'

    assert path_setup in launcher
    assert app_start in launcher
    assert launcher.index(path_setup) < launcher.index(app_start)


def test_run_batch_points_at_the_local_etabs_api_checkout():
    launcher = _launcher()
    assert 'set "ETABS_API_PATH=%LOCAL_ETABS%\\src"' in launcher
    # The editable link is a fallback, not something every launch pays for.
    assert "_editable_impl_etabs_api.pth" in launcher


def test_run_batch_adds_the_conda_dll_directories_to_path():
    # Without Library\bin on PATH, `import numpy` dies with a delay-load error
    # (0xc06d007f) and the window never appears.
    launcher = _launcher()
    assert "%PYDIR%Library\\bin" in launcher


def test_run_batch_does_not_pay_for_conda_run_on_the_normal_path():
    launcher = _launcher()
    fast_path = launcher.split("conda run", 1)[0]
    assert '"%PY%" -m civiltools' not in fast_path  # conda run is only the fallback
    assert "conda run" in launcher

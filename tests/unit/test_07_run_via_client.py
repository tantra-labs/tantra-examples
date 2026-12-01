"""backtesting/07_run_via_client: smoke test for the run-service client example.

The example degrades to a clear error at ``main()`` time (missing ``tantra.client``, or
``Client.inproc`` not available) instead of raising at import time, and runs via
``InprocTransport`` when the wheel ships it; this test exercises both contracts.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "examples" / "backtesting" / "07_run_via_client.py"


@pytest.fixture(scope="module")
def example():
    spec = importlib.util.spec_from_file_location("run_via_client", _PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_module_imports_cleanly(example):
    assert hasattr(example, "main")
    assert hasattr(example, "run_inproc")
    assert hasattr(example, "run_http")


def test_main_requires_data_dir(example):
    with pytest.raises(SystemExit):
        example.main([])


def test_main_reports_missing_client_surface(example, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(example, "Client", None)
    data_dir = tmp_path / "catalog"
    data_dir.mkdir()
    code = example.main(["--data-dir", str(data_dir), "--inproc"])
    assert code == 1
    err = capsys.readouterr().err
    assert "tantra.client" in err


def test_main_reports_inproc_not_implemented(example, capsys, monkeypatch, tmp_path):
    class _NoInprocClient:
        @classmethod
        def inproc(cls, *_args, **_kwargs):
            raise NotImplementedError("no inproc")

    monkeypatch.setattr(example, "Client", _NoInprocClient)
    data_dir = tmp_path / "catalog"
    data_dir.mkdir()
    code = example.main(["--data-dir", str(data_dir), "--inproc"])
    assert code == 1
    err = capsys.readouterr().err
    assert "inproc" in err


def test_main_inproc_runs_with_wheel(example, capsys, tmp_path):
    if example.Client is None:
        pytest.skip("tantra.client not installed")
    data_dir = tmp_path / "catalog"
    data_dir.mkdir()
    code = example.main(["--data-dir", str(data_dir), "--inproc"])
    assert code == 0
    out = capsys.readouterr().out
    assert "Inproc result:" in out

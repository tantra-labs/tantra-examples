"""01_loading_data regression test."""

from __future__ import annotations

import pytest


def test_example_01_round_trips_bars(load_example, capsys: pytest.CaptureFixture[str]) -> None:
    module = load_example("01_loading_data")
    result = module.main()
    captured = capsys.readouterr()
    assert result["bars_generated"] == 250
    assert result["rows_reloaded"] == 250
    assert result["monotonic_ts"] is True
    assert result["instrument"] == "NSE:NIFTY50-INDEX"
    assert float(result["last_close"]) > 0
    assert result["data_source"] == "synthetic (seed=42)"
    assert "DATA SOURCE: synthetic (seed=42)" in captured.err

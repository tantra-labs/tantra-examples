"""Unit tests for the R4 data-source banner helpers in tantra_examples.output."""

from __future__ import annotations

import io

import pytest

from tantra_examples.output import format_data_source_banner, print_data_source_banner


def test_format_data_source_banner_with_and_without_seed() -> None:
    assert format_data_source_banner("synthetic", seed=42) == "DATA SOURCE: synthetic (seed=42)"
    assert format_data_source_banner("synthetic") == "DATA SOURCE: synthetic"
    assert format_data_source_banner("lakehouse") == "DATA SOURCE: lakehouse"


def test_print_data_source_banner_defaults_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    print_data_source_banner("synthetic", seed=42)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.strip() == "DATA SOURCE: synthetic (seed=42)"


def test_print_data_source_banner_custom_stream() -> None:
    buf = io.StringIO()
    print_data_source_banner("synthetic", out=buf)
    assert buf.getvalue().strip() == "DATA SOURCE: synthetic"

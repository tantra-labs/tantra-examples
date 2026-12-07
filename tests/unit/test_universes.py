"""Plan 0005 Phase B: Unit tests for tantra_examples.universes via InstrumentMasterStore."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
from tantra.instrument import InstrumentId
from tantra.markets.india.universes import UniverseUnavailable
from tantra_data.domain.instrument_master import IndexMembership, Instrument
from tantra_data.store.instrument_master import DuckDbInstrumentMasterStore

from tantra_examples.universes import find_instrument_master_db_path, resolve_universe


def _seed_master(db_path: Path) -> None:
    store = DuckDbInstrumentMasterStore(db_path)
    try:
        for sym, list_d, delist_d in (
            ("COFORGE", dt.date(2015, 1, 1), None),
            ("PERSISTENT", dt.date(2015, 1, 1), None),
            ("OLDNAME", dt.date(2015, 1, 1), dt.date(2024, 6, 1)),
            ("NEWLIST", dt.date(2025, 1, 1), None),
        ):
            store.upsert_instrument(
                Instrument(
                    instrument=sym,
                    isin=None,
                    exchange="NSE",
                    listing_date=list_d,
                    delisting_date=delist_d,
                )
            )
        store.upsert_index_membership(
            IndexMembership(
                index_id="NIFTY_MIDCAP_150",
                instrument="COFORGE",
                from_date=dt.date(2020, 1, 1),
                to_date=None,
            )
        )
        store.upsert_index_membership(
            IndexMembership(
                index_id="NIFTY_MIDCAP_150",
                instrument="PERSISTENT",
                from_date=dt.date(2022, 1, 1),
                to_date=None,
            )
        )
        store.upsert_index_membership(
            IndexMembership(
                index_id="NIFTY_MIDCAP_150",
                instrument="OLDNAME",
                from_date=dt.date(2020, 1, 1),
                to_date=dt.date(2024, 6, 1),
            )
        )
        store.upsert_index_membership(
            IndexMembership(
                index_id="NIFTY_MIDCAP_150",
                instrument="NEWLIST",
                from_date=dt.date(2025, 1, 1),
                to_date=None,
            )
        )
    finally:
        store.close()


def test_resolve_universe_uses_instrument_master_pit(tmp_path: Path) -> None:
    db_path = tmp_path / "instrument_master.duckdb"
    _seed_master(db_path)

    early = resolve_universe("nifty_midcap_150", as_of=dt.date(2021, 6, 1), data_dir=tmp_path)
    assert early == [
        InstrumentId("COFORGE", "NSE"),
        InstrumentId("OLDNAME", "NSE"),
    ]

    mid = resolve_universe("NIFTY_MIDCAP_150", as_of=dt.date(2024, 9, 1), master_db=db_path)
    assert mid == [
        InstrumentId("COFORGE", "NSE"),
        InstrumentId("PERSISTENT", "NSE"),
    ]

    late = resolve_universe("nifty_midcap_150", as_of=dt.date(2025, 3, 1), data_dir=tmp_path)
    assert late == [
        InstrumentId("COFORGE", "NSE"),
        InstrumentId("NEWLIST", "NSE"),
        InstrumentId("PERSISTENT", "NSE"),
    ]


def test_resolve_universe_preserves_universe_unavailable_for_empty_pit(tmp_path: Path) -> None:
    db_path = tmp_path / "instrument_master.duckdb"
    _seed_master(db_path)

    with pytest.raises((UniverseUnavailable, LookupError)):
        resolve_universe("nifty_midcap_150", as_of=dt.date(2019, 1, 1), data_dir=tmp_path)


def test_resolve_universe_falls_back_to_wheel_for_registered_lists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TANTRA_DATA_DIR", str(tmp_path))
    assert find_instrument_master_db_path() is None
    nifty50 = resolve_universe("nifty50")
    assert len(nifty50) >= 45
    assert all(isinstance(i, InstrumentId) for i in nifty50)

    with pytest.raises(ValueError, match="unknown universe"):
        resolve_universe("definitely_nonexistent_index_xyz", data_dir=tmp_path)

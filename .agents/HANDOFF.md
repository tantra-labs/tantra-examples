# `tantra-examples` — Handoff

**Status** (2026-12-29): `main`; Alpha-30 flexible rebalance and PIT midcap rotation examples added (`ccbe890`); wheel-backed CI wired, plan 0006 retired (`bceacd1`). Cash-equity ids are series-free since root plan 0033.

## Phase / Slice Status
- **Open: gap 0013** (`docs/gaps/`): retire remaining `harness/{manifest,config,loader}.py` mirrors (low severity, R2 item from retired plan 0006).
- Done (git history): `_kernel` mirror fully dismantled (gaps 0001-0008, harness renamed `tantra_examples/harness/`); data-provisioning service `tantra_examples/provision/` (plan 0004; seam `python -m tantra_examples.provision.seam`); honba port stages 0-8; unit suite fully green with zero skips; `TANTRA_DATA_DIR` replaced the old env name.

## Decisions & Discoveries
- Harness (`harness/`) is app-layer only: it holds no wheel names; domain types come from the `tantra` wheel and `tantra_data`.
- Offline seam: tests needing the real multi-GB catalog use the synthetic lakehouse behind `TANTRA_DATA_DIR` (`tests/unit/conftest.py` `_real_catalog`).
- `pyproject.toml`: `pythonpath = ["."]` plus empty `__init__.py` in `tests/` dirs resolves unit/integration name collisions.
- Pitfalls contract: flat scripts have 2-3 bullets, topic scripts 3-6 (`test_pitfalls_sections.py`).
- Candidate follow-ons (not required): `harness/runner.py` vs wheel `tantra.backtest.session`; `harness/service.py` vs `tantra_data` service; end-to-end Decimal `metrics.fills_equity_curve` (curve and consumers must ship together).
- Documented float exceptions: Black-Scholes internals (example 13), grafted `metrics.py` stats.

## Immediate Next Step
- Close gap 0013; otherwise keep every numbered script runnable with its `tests/unit/` regression green.

## Operating Invariants
- Zero floats in financial math; deterministic offline runs; tests in `tests/` only; every `examples/strategies/<num>_<name>.py` has `tests/unit/test_<num>_<name>.py`.
- Gate: `ruff check . && ruff format --check . && mypy --strict && pytest -q`.

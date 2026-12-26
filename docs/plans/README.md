# Plans Index — `tantra-examples`

Per workspace rule `.agents/rules/gap-tracking.md`:
- Gaps are individual features (`docs/gaps/XXXX-*.md`).
- Plans are collections of gaps (`docs/plans/XXXX-*.md`).
- When implemented, plan documents are cleaned up from `docs/plans/` and recorded in this index.

## Active Plans

| # | Title | Target Scope | Status |
|---|-------|--------------|--------|
| *(none)* | — | — | — |

## Implemented Plans

| # | Title | Target Scope | Implemented In |
|---|-------|--------------|----------------|
| 0006 | tantra-examples design review (2026-11): runnable CI, wheel-backed harness & Decimal-correct teaching | `tantra_examples/`, `examples/`, `tests/`, CI | Retired 2026-12-26 (root plan 0027 step 27): gaps `0009`–`0012` and R1/R3/R4 closed; remaining R2 (`harness/{manifest,config,loader}.py` retirement) filed as gap `0013`. |
| 0001 | Example Notebooks for Fincept-Gap-Closing Features | `examples/` | Implemented in commit `552c873` (examples 12–15: portfolio allocation, Black-Scholes Greeks, timeseries forecast, Fama-MacBeth) |
| 0002 | Staged Port: `honba-examples` → `tantra-examples` | `examples/`, `tantra_examples/`, `tests/` | Implemented in commit `bbfa692` (all 9 stages 0–8 complete; 94 topic scripts, 130 test files) |
| 0003 | Dismantle `_kernel` — harness rename to `tantra_examples/harness/`, retarget all `_kernel.*` import sites, delete `_kernel/`, gate + follow-on candidates (T13.6–T13.7) | `tantra_examples/`, `examples/`, `tests/`, docs | 2026-11-16: `1acabfb9` (Thrust B rename + delete), `3c2e5ae` (HANDOFF/plan-commit hash); gate verified — `tests/unit` 909 passed / 51 skipped, zero new failures |
| 0004 | Data-Provisioning Microservice (download / dummy / Monte-Carlo) — **T15.1–T15.6 shipped 2026-11-16**: `tantra_examples/provision/` | new service component; `tantra_examples/provision/`, `tests/` | 2026-11-16: `f76428b` (M1), `5cd3897` (M2+M3), `7b98b78` (M4+M5), `36e468f` (M6) |
| 0005 | Categorised Screening, Universe & Rotation Examples — added `examples/screening/{09..12}`, `examples/universes/11_midcap_momentum_rotation.py`, `examples/strategies/17_sector_rotation.py`, `chains/catalog_preset_value.toml`; delegated `tantra_examples.universes` to `DuckDbInstrumentMasterStore`; parameterized all DuckDB SQL in `pipeline/` & `screening/` | `examples/`, `tantra_examples/`, `tests/` | 2026-12-07 — `ruff`, `mypy`, and full `pytest` (1224 passed) green |

## Cleanup note

The former `docs/roadmap/` (`roadmap.md` + `migration-verification.md`) was dismantled
into `docs/design/` (`architecture.md`, `implementation-record.md`, `code-migration-map.md`),
`docs/gaps/` (open mirror/stub items), and this index. Completed milestones are
recorded in [`docs/design/implementation-record.md`](../design/implementation-record.md);
no further roadmap documents exist.

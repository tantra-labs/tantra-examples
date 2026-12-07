# 0006 — tantra-examples design review (2026-11): runnable CI, wheel-backed harness & Decimal-correct teaching

**Status**: Partial (2026-12-07) — **0010**, **0011**, **0012**, **R1**, **R3**, **R4**, and `05_deployment.py` fixes implemented; **0009** and **R2** remain for Wave 4 (after upstream `tantra-ffi` wheel & `tantra-runtime` OpenAPI updates)
**Scope**: `tantra-examples` · **Umbrella**: root `docs/plans/0021-workspace-design-review-2026-11.md`

## 0. Executive Summary & Objective

The examples repo is the learning path users copy from, but its CI cannot import what it tests, its metrics and backtest records use floats while claiming exact Decimal, the `provision` service imports undeclared packages, and several harness modules still mirror code now owned by `tantra-strategies` and the wheel. This plan makes the CI gate real, removes float math from teaching code, and retires the remaining mirrors.

Non-goals: dismantling duplicated Rust/Python quant math (root gap 0015), the unified simulation model (root gap 0021) and the generic CI build (root plan 0023) are owned elsewhere; this plan only consumes them.

## 1. Context & Gaps Covered

| Gap | Title | Kind | Severity | Status |
|---|---|---|---|---|
| [0009](../gaps/0009-ci-installs-wheel-and-siblings.md) | CI installs neither the wheel nor the sibling packages | deployment | high | open (Wave 4) |
| 0010 | `metrics.py` float metrics duplicate the wheel | duplication | medium | closed |
| 0011 | `provision` server undeclared deps and OpenAPI copy | design-flaw | medium | closed |
| 0012 | `backtest.py` float fills and two engines | design-flaw | medium | closed |

Plan-only items (no standalone gap doc):

- **R1 — Smoke-run of `examples/` scripts** *(Closed)*: `tests/smoke/test_examples_run.py` discovers and executes every runnable CLI script offline against a seeded synthetic lakehouse and asserts the R4 synthetic banner.
- **R2 — Harness mirrors the manifest and runner owned elsewhere** *(Open — Wave 4)*: `tantra_examples/harness/manifest.py` mirrors `tantra_strategies.manifest`, and `harness/runner.py` / `harness/config.py` / `harness/loader.py` mirror wheel surfaces (`tantra-ffi` `StrategyRunner`). Retarget once Wave 4 wheel & runtime updates land.
- **R3 — Residual `honba` identifiers and graft provenance** *(Closed)*: Residual `honba` strings removed from `tantra_examples/`, `pyproject.toml`, and provenance comments; enforced by `tests/unit/test_catalog.py`.
- **R4 — Silent synthetic data in the loading-data path** *(Closed)*: `tantra_examples/output.py` emits `DATA SOURCE: synthetic (seed=...)` banner to stderr; `AmfiNavLoader.load_category` raises `AmfiCategoryUnavailableError` instead of fabricating `{}`.

## 2. Remaining Work (Wave 4)

1. **0009**: wheel + sibling install, extras, version ranges, and wheel-hash cache in `.github/workflows/ci.yml` once `tantra-ffi` wheel artifacts are updated in Wave 4.
2. **R2**: retarget examples to `tantra_strategies.manifest`; replace `harness/runner.py` with the wheel `StrategyRunner`; keep only `ports.py` and `testing.py` doubles.

## 3. Exit Criteria Status

1. CI clean-runner wheel + sibling install (`0009`) — *pending Wave 4*.
2. No `float` in public fill/order records (`FillRecord`, `OrderEvent`) or `metrics.py` (`curve_metrics`, `_xirr`, `exposure_metrics`, `sharpe_ratio`, `sortino_ratio`, `max_drawdown`); Decimal parity & property tests pass — *Done*.
3. `provision` extra declared in `pyproject.toml`, example-only notice + lifespan shutdown added, committed `openapi.json` removed — *Done*.
4. Zero `honba` identifiers remain in `tantra_examples/` or `pyproject.toml` — *Done*.
5. Every runnable example script smoke-run offline with synthetic banner assertions and fixed `05_deployment.py` (`tantra --config ... serve ...` + `tantra_strategies.manifest.validate`) — *Done*.
6. `harness/manifest.py`, `harness/runner.py`, `harness/config.py`, and `harness/loader.py` mirrors retired (`R2`) — *pending Wave 4*.

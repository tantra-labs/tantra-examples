# Gap Index — `tantra-examples`

Per workspace rule `.agents/rules/gap-tracking.md`:

- **Gaps** (`docs/gaps/XXXX-*.md`): individual missing features / stubs / mirrors /
  hardcoded stand-ins.
- **Plans** (`docs/plans/XXXX-*.md`): collections of gaps.
- Numbering is per-repo, sequential, never reused.

Dismantled from the former `docs/roadmap/` directory: completed milestones now live in
[`docs/design/implementation-record.md`](../design/implementation-record.md) and the
file mapping in [`docs/design/code-migration-map.md`](../design/code-migration-map.md);
the remaining work is enumerated below.

Every gap names the owning repo so that when the owning surface ships, closing the gap
here means deleting the mirrored code and re-pointing consumers.

## Open Gaps

| # | Title | Severity | Status | Plan |
| :--- | :--- | :--- | :--- | :--- |
| [0013](0013-retire-harness-manifest-and-loader-mirrors.md) | Retire remaining `harness/{manifest,config,loader}.py` mirrors | low | open (2026-12-26) | root [0027](../../../docs/plans/0027-backlog-burn-down.md) §4 |

## Closed Gaps

| # | Title | Closed In |
| :--- | :--- | :--- |
| 0009 | CI installs neither the wheel nor the sibling packages | 2026-12-26 (root plan 0027 step 26): added `<0.2` upper bounds in `pyproject.toml`, updated `.github/workflows/ci.yml` to check out superproject + submodules, build `tantra` wheel (`--profile prod`), install sibling packages + `.[dev,ai,screening,provision]`, and run `ruff check`, `ruff format --check`, `mypy tantra_examples`, and `pytest -q tests/unit`; removed `-0` workaround from `examples/basic/06_paper_trading.py` |
| 0014 | Bring remaining examples up to CLI parameterization, rich display, and Lakehouse v3 parity | 2026-12-27: added Lakehouse v3 fallback (`load_daily_closes` + `reference/index_membership`) to `examples/backtesting/{10,11}`; standardized remaining examples across all 13 directories on `argparse`/`TantraExample` scalar CLI flags (`--format`, `--width`, domain flags) and colorful `tantra.display.render` tables; fixed `ConversionError` float quantities in `strategies/`, `ai_research/`, `basic/04`, `options/02-06`, and `storage/04` (`ruff check` clean; `tests/smoke/test_examples_run.py` 118/118 passed) |
| 0001 | tantra-wheel-algo-analytics-surface — wheel `tantra.algo_analytics` / `tantra.quant` / `tantra.optimizer` shipped; mirror (`optimizer/algo_analytics/` + `quant.py`) deleted; consumers retargeted | 2026-11-15 (T9.3; tantra-ffi `d79d31b` + `6ac14dd`, tantra-examples closure) |
| 0002 | tantra-wheel-ai-provider-surface — wheel `tantra.ai` (ask/decision/knowledge/llm.provider) shipped; `_kernel/ai/` + `fake_llm.py` + `decision_guard.py` deleted; consumers retargeted; 4 design-only scripts un-skipped; `nl_support.py` retained as screener harness | 2026-11-15 (ex 0002 closure; tantra-ffi + tantra-examples) |
| 0003 | tantra-data-nav-loaders — `tantra_data.loaders.{amfi,nse,yfinance}` + `domain.quantity` shipped; wheel `tantra.screener` (catalog/coverage) shipped; `_kernel/data/`+`_kernel/screener/`+`amfi.py`+`bhavcopy.py` deleted; consumers retargeted; `TANTRA_DATA_DIR` offline seam kept (real catalog absent from CI) | 2026-11-15 (ex 0003 closure; tantra-data + tantra-ffi + tantra-examples) |
| 0004 | tantra-wheel-display-universes-client — wheel `tantra.display` + `tantra.markets.india` (costs/settlement) + `tantra.markets.india.universes` + `tantra.cli.data` shipped; `display_style.py`/`universe_lists.py`/`pipeline/io.py` + `_kernel/markets/india/` + `_kernel/cli/` deleted; consumers retargeted; `tantra.client` (REST) remains a separate future surface (options/* keep the best-effort try-import) | 2026-11-15 (ex 0004 closure; tantra-ffi + tantra-examples) |
| 0005 | tantra-exec-freeze-slicer-mirror — wheel `tantra.sizing` freeze-slicing (`freeze_limit_qty`/`slice_order`/`verify_slices`) shipped; `options/__init__.py` mirror removed; consumers retargeted | 2026-11-15 (T9.7; tantra-ffi `d79d31b`, tantra-examples closure) |
| 0006 | tantra-wheel-kernel-domain-surface — the Decimal-canonical wheel kernel-domain layer shipped (money/position/trade/instrument/entities, bar, tick, order, order_state, execution, indicators, base/context, declarative, portfolio_strategy, wire, store, backtest sims); the 166-file `_kernel` mirror's kernel-domain portion deleted; every `_kernel.*` consumer retargeted to the wheel; `[[tool.mypy.overrides]]` dropped | 2026-11-15 (ex 0006 closure; tantra-ffi wheel commits, tantra-examples closure `2684d34` etc.) |
| 0007 | tantra-adapters-framework-surface — wheel `tantra.adapters` shipped; `_kernel/adapters/` (13 modules) deleted; consumers retargeted | 2026-11-15 (ex 0007 closure; tantra-ffi + tantra-examples) |
| 0008 | runtime-session-surface — wheel `tantra.backtest.session` shipped (`Tantra.backtest` next-open fills, India delivery costs, T+1 settlement); wheel `algo_analytics` retargeted; `_kernel/session.py` deleted | 2026-11-15 (ex 0008 closure; tantra-ffi + tantra-examples) |
| 0010 | `metrics.py` float metrics duplicate the wheel — `curve_metrics`, `_xirr`, `exposure_metrics`, `sharpe_ratio`, `sortino_ratio`, `max_drawdown` converted to pure `Decimal` delegating to wheel `curve_sharpe_max_drawdown`; optimizer examples `01`/`02` accumulate `Decimal` P&L; `test_metrics_decimal.py` + `test_metrics_property.py` passing | 2026-12-07 (Plan `0006` Phase B) |
| 0011 | `provision` server undeclared deps and OpenAPI copy — declared `[project.optional-dependencies] provision` (`fastapi`, `uvicorn`) + `duckdb` in `dev`; marked `provision/server.py` example-only with lifespan shutdown; deleted hand-committed `provision/openapi.json` and added schema drift test in `tests/unit/test_provision_server.py` | 2026-12-07 (Plan `0006` Phases A & B) |
| 0012 | `backtest.py` float fills and two engines — converted `FillRecord.{quantity,price}` and `OrderEvent.quantity` to pure `Decimal`; delegated `nse_equity_delivery_fill_cost` to `tantra.markets.india.costs`; removed stale `honba` graft comments; verified via `tests/unit/test_backtest_parity.py` | 2026-12-07 (Plan `0006` Phase B) |

Status values: `open` (mirror/stub is live in this repo; filing doc exists) ·
`closed` (owner shipped; the gap doc is deleted with the mirror's removal — see the
closing commit).

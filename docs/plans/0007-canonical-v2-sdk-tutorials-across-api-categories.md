# 0007 — Canonical `/api/v2` SDK Tutorials Across the 12 API Categories

**Status**: Proposed (2026-12-30)  
**Master Plan**: root [`0037`](../../../docs/plans/0037-systematic-categorized-api-architecture.md)  
**Target Scope**: `tantra-examples` (`examples/`, `tantra_examples/`, `tests/`)

---

## 0. Executive Summary & Objective

Update `tantra-examples` (L6 Learning Path) so every runnable tutorial demonstrates the canonical typed `tantra.client.Client` (`Client.inproc` offline and `Client.http` remote), zero-copy Arrow `PyCapsule` readers, and canonical `EXCHANGE:SYMBOL` identifiers across Categories `C1`–`C12`, adding deterministic end-to-end examples for smart/basket/multi-leg-options execution, pre-trade margin & statutory fee estimation, Black-76 option-chain Greeks, and ACP agent research workflows.

---

## 1. Context & Gaps Covered

| Gap | Summary |
|---|---|
| [`0015`](../gaps/0015-migrate-examples-to-typed-v2-client-and-cover-broker-workflows.md) | Migrate examples off untyped dict/`SYMBOL.EXCHANGE` patterns onto typed `tantra.client.Client` + canonical `EXCHANGE:SYMBOL` IDs, and add deterministic `Client.inproc` tutorials for `C4`–`C8`/`C11` workflows |

---

## 2. Component Specifications & Phases

### Phase 1 — Typed `Client.inproc` / `Client.http` Migration & Category Tutorials (`0015`)
1. Update existing tutorials in `examples/` and helpers in `tantra_examples/` (`bars.py`, `backtest.py`, `sdk.py`, `universes.py`) to use typed `tantra.client.Client` models (`tantra-ffi` plan `0007`), Arrow `PyCapsule` zero-copy series, and canonical `NSE:SYMBOL` IDs (pairing with gap `0013` harness retirement).
2. Add deterministic offline-runnable tutorials (against `Client.inproc` + seeded fixtures, zero network required in CI) covering:
   - Smart target-position & BUY-before-SELL basket/multi-leg `ATM`/`OTM` options execution (`C4`–`C5`);
   - Pre-trade single/basket SPAN+exposure margin & DP-inclusive fee estimation (`C6`);
   - Black-76 option-chain Greeks, synthetic future basis, and FY capital-gains reporting (`C7`–`C8`);
   - ACP research dossier generation & verification (`C11`).

### Verification
- `ruff check . && ruff format --check .`, `mypy --strict`, `pytest -v`.

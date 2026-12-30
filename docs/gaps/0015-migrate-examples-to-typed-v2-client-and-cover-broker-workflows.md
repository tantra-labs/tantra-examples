# Gap 0015 — Examples use untyped `Client` dicts, legacy ID shims, and lack tutorials for smart/multi-leg orders, margin checks, Black-76 chains, and ACP

- **Status**: open (2026-12-30)
- **Plan**: [`0007`](../plans/0007-canonical-v2-sdk-tutorials-across-api-categories.md) (root [`0037`](../../../docs/plans/0037-systematic-categorized-api-architecture.md))
- **Target Scope**: `examples/`, `tantra_examples/`

## What's stubbed or hardcoded

1. Existing Python examples (`examples/`, `tantra_examples/{sdk,bars,backtest}.py`) interact with `tantra.client.Client`'s untyped `Any` dict responses (`tantra-ffi` gap `0018`) and local helper shims (`gap 0013`) rather than typed `Decimal` SDK models, Arrow `PyCapsule` zero-copy bar streams, and canonical `EXCHANGE:SYMBOL` path IDs.
2. There are zero runnable tutorials demonstrating `C4`–`C8` and `C11` platform APIs: position-aware `smart` orders, `ModifyRequest`, GTT/Super orders, BUY-before-SELL multi-leg `ATM`/`ITM`/`OTM` options orders, `/margins/{orders,basket}` pre-trade margin estimation, Black-76 option-chain Greeks, or `/api/v2/acp` client sessions.

## Why

`tantra.client.Client` only wrapped 15 routes (`tantra-ffi` gap `0018`) and `tantra-runtime` had not yet exposed typed `C4`–`C8` endpoints (`tantra-runtime` gaps `0079, 0080`).

## How to close it

1. Migrate all tutorials in `examples/` and `tantra_examples/` onto typed `tantra.client.Client` / `AsyncClient` and Arrow `PyCapsule` zero-copy bar readers with canonical `EXCHANGE:SYMBOL` IDs.
2. Add deterministic `Client.inproc`-tested tutorials for smart/basket/multi-leg-options execution, pre-trade margin & fee estimation, Black-76 option-chain Greeks, and ACP dossier verification (`ruff check . && mypy --strict && pytest -v`).

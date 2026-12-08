# tantra-examples (L6)
Numbered learning path of runnable reference scripts (data loading, indicators, order lifecycle, bracket orders, partial fills, multi-symbol portfolios).

## Invariants
- Every `examples/strategies/<num>_<name>.py` has a regression test `tests/unit/test_<num>_<name>.py`; scripts stay runnable.
- Exact decimal math; no inline `test_*` in source files.
- Stubbed/sample data needs a filed and cited gap in the owning repo.

## Required skills & rules
- Skills: `simplify`, `code-review` (reviewer pass after non-trivial implementation).
- Rules (auto-load on matching files): testing-and-verification, coding-and-ddd (Decimal from strings, never floats), interface-first-and-modularity, gap-tracking; plus gap-tracking/handoff-hygiene when touching `docs/{gaps,plans}` or `.agents/HANDOFF.md`.

## Verify
`ruff check . && ruff format --check . && mypy --strict && pytest -v`

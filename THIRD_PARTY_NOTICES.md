# Third-Party Notices — `tantra-examples`

`tantra-examples` standalone Python source is licensed under `MIT` (see `LICENSE`).
Because `tantra-examples` depends on the `tantra` PyO3/Arrow wheel (`AGPL-3.0-or-later`)
and `tantra-strategies` (which includes `CC-BY-NC-SA-4.0` and `MPL-2.0` library
provenance entries), combined distributions linking `tantra` are governed by
`AGPL-3.0-or-later` and non-commercial provenance terms apply to marked strategy/indicator
entries (see root `NOTICE`, `THIRD_PARTY_NOTICES.md`, and `tantra-strategies/NOTICE`).

Core runtime dependencies:
- `tantra` (`AGPL-3.0-or-later`)
- `tantra-adapters` (`MIT` standalone; links `tantra`)
- `tantra-data` (`MIT`)
- `tantra-strategies` (`MIT` SDK; `CC-BY-NC-SA-4.0` / `MPL-2.0` marked entries)
- `polars` (`MIT`)
- `pydantic` (`MIT`)
- `httpx` (`BSD-3-Clause`)
- `duckdb` (`MIT`, dev/screening extra)

Optional extras (`[ai]`, `[optimizer]`, `[mutual-funds]`, `[provision]`):
- `optuna` (`MIT`), `scipy` (`BSD-3-Clause`), `matplotlib` (`PSF-2.0`),
  `fastapi` (`MIT`), `uvicorn` (`BSD-3-Clause`)

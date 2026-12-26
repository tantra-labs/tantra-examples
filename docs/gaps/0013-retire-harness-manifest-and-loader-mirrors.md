# 0013 — Retire remaining `harness/{manifest,config,loader}.py` mirrors

- **Severity**: low
- **Source**: Remaining R2 item from retired `tantra-examples` plan `0006`

## Gap

`tantra_examples/harness/manifest.py`, `config.py`, and `loader.py` still mirror surfaces owned by `tantra_strategies.manifest` and the wheel `StrategyRunner` (while `harness/runner.py` was migrated onto `RiskEngine` in Step 24).

## Exit Criteria

- Retarget example scripts to `tantra_strategies.manifest` and wheel `StrategyRunner`.
- Delete `tantra_examples/harness/{manifest,config,loader}.py`, keeping only `ports.py` and `testing.py` doubles.

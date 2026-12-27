"""ai_research/05_rl_training: design notes for reinforcement-learning training.

This is a design-documentation script: it prints the design notes below and the
optional-dependency requirement. torch and gymnasium are optional extras and are never
imported by this script or anywhere in the default install. ``tantra.ai.rl.*`` does not
ship in the wheel.

Run::

    python examples/ai_research/05_rl_training.py

Pitfalls::

    - Train/test leakage: split by time, never shuffle episodes across the split, fit feature
      scaling on the training period only, and score on a later period that was never used to pick
      hyperparameters or a checkpoint.
    - Reward hacking: an agent maximises the reward as the simulator computes it. With same-bar
      fills, no impact or free leverage it will learn those artifacts. Put costs and risk
      in the reward and inspect the learned actions, not just the final equity.
    - Overfitting one path: a policy trained on a single price path, synthetic or real, can
      memorise it. Train on many paths, and report the spread across several seeds and regimes,
      not the best run.
    - Synthetic data says nothing about markets: a policy that beats a random-walk environment has
      learned the generator, and one that wins on it proves no edge.
    - Non-stationarity: a policy fit to one regime or to today's survivors can fail when the
      universe or volatility changes. Walk forward and re-test on a point-in-time universe.
"""

from __future__ import annotations

import sys

from tantra.display import Column, render

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.output import OutputFormat, add_output_args, resolve_output

__all__ = ["DESIGN_NOTES", "main"]

DESIGN_NOTES = (
    "Reinforcement-learning training for trading strategies is documented design, not a shipped "
    "surface: tantra.ai.rl.* does not exist in the wheel. When it ships, the trainer must run "
    "against an offline simulator (the same Decimal bars as the backtester), keep torch and "
    "gymnasium as optional extras, and defend against every pitfall above. A trainer on live "
    "data with a learned reward is a strategy that must still pass the same risk gate and "
    "replayable-journal discipline as any other."
)


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    payload = {
        "status": "design_only",
        "surface": "tantra.ai.rl.*",
        "optional_extras": ["torch", "gymnasium"],
        "notes": DESIGN_NOTES,
    }
    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(payload, args.out)
    else:
        rows = [
            {"item": "Surface", "detail": "tantra.ai.rl.* (documented design, not shipped)"},
            {"item": "Optional Extras", "detail": "torch, gymnasium (never imported here)"},
            {"item": "Notes", "detail": DESIGN_NOTES},
        ]
        render(
            rows,
            [
                Column("item", "Item", style="bold cyan"),
                Column("detail", "Detail", style="white", max_width=72),
            ],
            opts.fmt,
            title="RL Training (Design Notes)",
            width=opts.width,
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

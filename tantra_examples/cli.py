"""Tiny CLI helpers shared by the example scripts (parser, ``--out``, JSON emit)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tantra.display import Column, render

from tantra_examples.output import OutputFormat, add_output_args, resolve_output

__all__ = [
    "add_out_arg",
    "emit_json",
    "make_parser",
    "run_example",
]


def make_parser(doc: str | None) -> argparse.ArgumentParser:
    """Parser whose description is the first paragraph of ``doc``."""
    return argparse.ArgumentParser(description=(doc or "").split("\n\n")[0])


def add_out_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", type=Path, default=None, help="also write the JSON here")


def emit_json(result: Any, out: Path | None) -> None:
    """Print ``result`` as indented JSON; also write it to ``out`` when given."""
    text = json.dumps(result, indent=2, default=str)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n")
    print(text)


def run_example(
    run: Callable[..., Any],
    doc: str | None,
    add_args: Callable[[argparse.ArgumentParser], None] | None = None,
    *,
    argv: list[str] | None = None,
    to_kwargs: Callable[[argparse.Namespace], dict[str, Any]] | None = None,
) -> int:
    """Parse ``argv``, call ``run(**kwargs)``, emit JSON or a ``tantra.display`` table, return 0."""
    parser = make_parser(doc)
    if add_args:
        add_args(parser)
    add_out_arg(parser)
    add_output_args(parser)
    parser.set_defaults(output_format=OutputFormat.JSON)
    args = parser.parse_args(argv)
    opts = resolve_output(args)
    if to_kwargs:
        kwargs = to_kwargs(args)
    else:
        kwargs = {
            k: v for k, v in vars(args).items() if k not in ("out", "output_format", "output_width")
        }
    result = run(**kwargs)

    if opts.fmt is OutputFormat.JSON:
        emit_json(result, args.out)
        return 0

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2, default=str) + "\n")

    if opts.fmt is OutputFormat.PLAIN:
        if isinstance(result, dict):
            strat = result.get("strategy")
            name = strat.get("name") if isinstance(strat, dict) else strat
            print(name or "ok")
        else:
            print(result)
        return 0

    rows: list[dict[str, Any]] = []
    if isinstance(result, dict):
        for k, v in result.items():
            if isinstance(v, dict):
                summary_val = ", ".join(
                    f"{sk}={len(sv) if isinstance(sv, list) else sv}"
                    for sk, sv in list(v.items())[:5]
                )
                rows.append({"field": k, "value": summary_val})
            elif isinstance(v, list):
                rows.append({"field": k, "value": f"{len(v)} items"})
            else:
                rows.append({"field": k, "value": str(v)})
    else:
        rows.append({"field": "result", "value": str(result)})

    title = (doc or "Tantra Example").strip().splitlines()[0]
    render(
        rows,
        [
            Column("field", "Field", style="bold cyan"),
            Column("value", "Value", style="green"),
        ],
        fmt=opts.fmt,
        title=title,
        width=opts.width,
    )
    return 0

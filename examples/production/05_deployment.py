"""production/05_deployment: Systemd/container deployment configuration.

Generates systemd service files, Docker Compose, and environment configuration
for production deployment of Tantra strategies.

Run::

    python examples/production/05_deployment.py --output /etc/tantra/
    python examples/production/05_deployment.py  # prints to stdout

Pitfalls::

    - Generated units validate strategy manifests via
      ``python -m tantra_strategies.manifest.validate`` and serve the runtime via
      ``tantra --config ... serve ...``. Treat the generated files as a template
      and wire your broker credentials and monitoring ports before enabling them.
    - Secrets: .env.template has blank DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN. The real .env must be
      mode 600, owned by the service user and never committed. `COPY . .` bakes it into the image
      unless .dockerignore excludes it, and EnvironmentFile=- means a missing file is silently
      ignored, so the service can start without credentials.
    - Config drift: capital and risk limits appear in both the .env and the TOML with nothing saying
      which wins. The unit reads {workdir}/config but the script writes under --output, so they
      agree only when those match. The base image is python:3.11-slim with an unpinned
      requirements.txt and an image tagged :latest, so a redeploy can change behaviour.
    - Restarts and shutdown: only the default SIGTERM is configured, with no ExecStop or timeout to
      cancel open orders. A restart mid-session must reconcile with the broker, and containers
      set TZ=Asia/Kolkata so session times align with IST. strategy_name is validated, since it
      becomes file names.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

from tantra.display import Column, render

from tantra_examples.cli import add_out_arg, emit_json, make_parser
from tantra_examples.output import OutputFormat, add_output_args, resolve_output

__all__ = ["main", "run"]

_STRATEGY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


SYSTEMD_SERVICE = """[Unit]
Description=Tantra Trading Strategy: {strategy_name}
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User={user}
Group={group}
WorkingDirectory={workdir}
Environment=PYTHONPATH={workdir}
Environment=TANTRA_STRATEGIES_DIR={strategies_dir}
Environment=TZ=Asia/Kolkata
EnvironmentFile=-{env_file}
ExecStartPre={python} -m tantra_strategies.manifest.validate --quiet
ExecStart=/usr/local/bin/tantra --config {config_file} serve {workdir}/data --addr 127.0.0.1:8000
Restart=on-failure
RestartSec=10
StandardOutput=journal
StandardError=journal
SyslogIdentifier=tantra-{strategy_name}

# Security
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths={workdir}/logs {workdir}/data

[Install]
WantedBy=multi-user.target
"""

DOCKER_COMPOSE = """version: '3.8'

services:
  tantra-{strategy_name}:
    image: tantra/{strategy_name}:latest
    build:
      context: .
      dockerfile: Dockerfile
    container_name: tantra-{strategy_name}
    restart: unless-stopped
    environment:
      - PYTHONPATH=/app
      - TANTRA_STRATEGIES_DIR=/app/strategies
      - TZ=Asia/Kolkata
    env_file:
      - .env
    volumes:
      - ./config:/app/config:ro
      - ./logs:/app/logs
      - ./data:/app/data
    networks:
      - tantra-net
    deploy:
      resources:
        limits:
          cpus: '1'
        reservations:
          cpus: '0.5'
          memory: 512M

networks:
  tantra-net:
    driver: bridge
"""

DOCKERFILE = (
    """FROM python:3.11-slim

WORKDIR /app
ENV TZ=Asia/Kolkata

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \\
    gcc \\
    libpq-dev \\
    && rm -rf /var/lib/apt/lists/*

# Install Tantra and dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application
COPY . .

# Non-root user
RUN useradd -m -u 1000 tantra && chown -R tantra:tantra /app
USER tantra

"""
    'CMD ["/usr/local/bin/tantra", "--config", "config/{strategy_name}.toml", '
    '"serve", "/app/data", "--addr", "0.0.0.0:8000"]\n'
)

ENV_TEMPLATE = """# Tantra Production Environment
# Copy to .env and fill in values

# Adapter credentials
DHAN_CLIENT_ID=
DHAN_ACCESS_TOKEN=

# Strategy config
STRATEGY_NAME=sma_crossover
SYMBOL=RELIANCE
EXCHANGE=NSE
TIMEFRAME=1d
CAPITAL=100000
FAST_PERIOD=10
SLOW_PERIOD=30

# Risk limits
MAX_POSITION_PCT=0.1
MAX_DAILY_LOSS=50000
MAX_DRAWDOWN_PCT=0.15

# Logging
LOG_LEVEL=INFO
LOG_FILE=/app/logs/tantra.log

# Monitoring
METRICS_PORT=9090
HEALTH_PORT=9091
"""


def run(
    strategy_name: str = "sma_crossover",
    output: Path | None = None,
    user: str = "tantra",
    group: str = "tantra",
    workdir: str = "/opt/tantra",
    strategies_dir: str = "/opt/tantra/strategies",
    python: str = "/usr/bin/python3",
) -> dict[str, Any]:
    if not _STRATEGY_NAME.fullmatch(strategy_name) or ".." in strategy_name:
        raise ValueError(
            f"invalid strategy name {strategy_name!r}: use letters, digits, '_', '-' and '.' only"
        )
    config = {
        "strategy_name": strategy_name,
        "user": user,
        "group": group,
        "workdir": workdir,
        "strategies_dir": strategies_dir,
        "python": python,
        "env_file": f"{workdir}/.env",
        "config_file": f"{workdir}/config/{strategy_name}.toml",
    }

    systemd = SYSTEMD_SERVICE.format(**config)
    docker_compose = DOCKER_COMPOSE.format(strategy_name=strategy_name)
    dockerfile = DOCKERFILE.format(strategy_name=strategy_name)
    env = ENV_TEMPLATE

    if output:
        output = Path(output)
        output.mkdir(parents=True, exist_ok=True)

        # Systemd
        (output / f"tantra-{strategy_name}.service").write_text(systemd)

        # Docker
        (output / "docker-compose.yml").write_text(docker_compose)
        (output / "Dockerfile").write_text(dockerfile)

        # Env template
        (output / ".env.template").write_text(env)

        # Config directory
        (output / "config").mkdir(exist_ok=True)
        config_toml = f"""# {strategy_name} production config
[strategy]
name = "{strategy_name}"
symbol = "RELIANCE"
exchange = "NSE"
timeframe = "1d"
capital = 100000
fast_period = 10
slow_period = 30

[risk]
max_position_pct = 0.1
max_daily_loss = 50000
max_drawdown_pct = 0.15

[adapter]
name = "dhan"
# client_id and access_token from .env

[session]
log_level = "INFO"
metrics_port = 9090
"""
        (output / f"config/{strategy_name}.toml").write_text(config_toml)

        return {
            "status": "written",
            "output_dir": str(output),
            "files": [
                f"tantra-{strategy_name}.service",
                "docker-compose.yml",
                "Dockerfile",
                ".env.template",
                f"config/{strategy_name}.toml",
            ],
        }

    return {
        "status": "stdout",
        "systemd_service": systemd,
        "docker_compose": docker_compose,
        "dockerfile": dockerfile,
        "env_template": env,
    }


def main(argv: list[str] | None = None) -> int:
    parser = make_parser(__doc__)
    parser.add_argument("--strategy", type=str, default="sma_crossover")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--user", type=str, default="tantra")
    parser.add_argument("--group", type=str, default="tantra")
    parser.add_argument("--workdir", type=str, default="/opt/tantra")
    parser.add_argument("--strategies-dir", type=str, default="/opt/tantra/strategies")
    parser.add_argument("--python", type=str, default="/usr/bin/python3")
    add_out_arg(parser)
    add_output_args(parser)
    args = parser.parse_args(argv)
    opts = resolve_output(args)

    result = run(
        strategy_name=args.strategy,
        output=args.output,
        user=args.user,
        group=args.group,
        workdir=args.workdir,
        strategies_dir=args.strategies_dir,
        python=args.python,
    )

    if opts.fmt is OutputFormat.JSON or args.out:
        emit_json(result, args.out)
    elif args.output is None:
        rows = [
            {
                "artifact": "systemd_service",
                "lines": len(result["systemd_service"].splitlines()),
                "preview": result["systemd_service"].splitlines()[0],
            },
            {
                "artifact": "docker_compose",
                "lines": len(result["docker_compose"].splitlines()),
                "preview": result["docker_compose"].splitlines()[0],
            },
            {
                "artifact": "dockerfile",
                "lines": len(result["dockerfile"].splitlines()),
                "preview": result["dockerfile"].splitlines()[0],
            },
            {
                "artifact": "env_template",
                "lines": len(result["env_template"].splitlines()),
                "preview": result["env_template"].splitlines()[0],
            },
        ]
        render(
            rows,
            [
                Column("artifact", "Template", style="bold cyan"),
                Column("lines", "Lines", align="right", style="green"),
                Column("preview", "Header", style="dim"),
            ],
            opts.fmt,
            title=f"Deployment Templates ({args.strategy})",
            width=opts.width,
        )
    else:
        rows = [{"file": p} for p in result.get("files", [])]
        render(
            rows,
            [Column("file", "Generated File", style="green")],
            opts.fmt,
            title=f"Deployment Files Written ({args.strategy})",
            width=opts.width,
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())

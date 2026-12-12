#!/usr/bin/env python3
"""Start an embedded PostgreSQL 16.2 for local development (no Docker, no admin).

    uv run python scripts/dev_pg.py             # print URL, serve until Ctrl+C
    uv run python scripts/dev_pg.py --no-hold   # start, print, stop (smoke check)

The data directory defaults to ``<repo>/.pgdata`` and is git-ignored. Paste the printed
URL into ``QB_DATABASE_URL`` (the scheme is rewritten to ``postgresql+psycopg://`` on the
second line). This is the documented fallback when Docker is unavailable; hosts with
Docker should use ``docker-compose.dev.yml``.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time


def main(argv: list[str] | None = None) -> int:
    repo_root = pathlib.Path(__file__).resolve().parents[2]

    parser = argparse.ArgumentParser(description="Run an embedded PostgreSQL 16 server")
    parser.add_argument(
        "--data-dir",
        type=pathlib.Path,
        default=repo_root / ".pgdata",
        help="cluster directory (default: <repo>/.pgdata)",
    )
    parser.add_argument(
        "--no-hold",
        action="store_true",
        help="start, print the URL and stop immediately (smoke test)",
    )
    args = parser.parse_args(argv)

    import pgserver  # imported lazily so --help works without the dev dependency

    args.data_dir.mkdir(parents=True, exist_ok=True)
    server = pgserver.get_server(args.data_dir)
    url = server.get_uri()
    sqlalchemy_url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    print(url)
    print(f"QB_DATABASE_URL={sqlalchemy_url}", file=sys.stderr)

    try:
        if args.no_hold:
            print("embedded PostgreSQL started and stopped successfully", file=sys.stderr)
            return 0
        print("Embedded PostgreSQL is running. Press Ctrl+C to stop.", file=sys.stderr)
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        return 0
    finally:
        server.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())

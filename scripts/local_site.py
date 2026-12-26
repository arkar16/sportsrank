"""Query the local site database or render its pages: `sql`, `render`."""

import argparse
import io
import os
from pathlib import Path
import re
import sqlite3
from statistics import mean
from time import perf_counter
from urllib.parse import urlsplit

from web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
DATABASE = Path(os.environ.get("SPORTSRANK_DB", ROOT / ".sportsrank/web/sportsrank.sqlite3"))


def tables(db, names=None):
    """Describe each table on one line, limited to the named ones."""
    found = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    for table in found:
        if names is None or table in names:
            yield f"{table}({', '.join(row[1] for row in db.execute(f'PRAGMA table_info({table})'))})"


def query(path, statement, limit=200):
    db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        if not statement:
            return "\n".join(tables(db))
        try:
            cursor = db.execute(statement)
        except sqlite3.OperationalError as error:
            used = set(re.findall(r"\b(?:from|join)\s+(\w+)", statement, re.I))
            known = "\n".join(tables(db, used)) or "\n".join(tables(db))
            raise ValueError(f"{error}\n{known}") from error
        rows = cursor.fetchmany(limit + 1)
        lines = ["\t".join(column[0] for column in cursor.description or ())]
        lines += ["\t".join("" if value is None else str(value) for value in row) for row in rows[:limit]]
        if len(rows) > limit:
            lines.append(f"Stopped after {limit} rows.")
        return "\n".join(lines)
    finally:
        db.close()


def render(app, url):
    """Return the status, body and seconds for one uncompressed GET."""
    parts, status = urlsplit(url), []
    environ = {"REQUEST_METHOD": "GET", "PATH_INFO": parts.path, "QUERY_STRING": parts.query, "SERVER_NAME": "localhost",
               "SERVER_PORT": "8080", "wsgi.url_scheme": "http", "wsgi.input": io.BytesIO(), "wsgi.errors": io.StringIO()}
    started = perf_counter()
    body = b"".join(app(environ, lambda code, headers, exc_info=None: status.append(code)))
    return status[0], body, perf_counter() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DATABASE)
    commands = parser.add_subparsers(dest="command", required=True)
    sql = commands.add_parser("sql", help="run a read-only query, or list every table's columns when given none")
    sql.add_argument("statement", nargs="?")
    page = commands.add_parser("render", help="print each page's status, size in bytes and average render time")
    page.add_argument("urls", nargs="+", metavar="PATH")
    page.add_argument("--repeat", type=int, default=1)
    page.add_argument("--save", type=Path, metavar="DIR", help="also write each page's HTML here")
    args = parser.parse_args()
    if not args.db.is_file():
        parser.exit(1, f"No site database at {args.db}. Pass --db, or build one with `python -m web export`.\n")
    if args.command == "sql":
        try:
            print(query(args.db, args.statement))
        except ValueError as error:
            parser.exit(1, f"{error}\n")
        return
    app = create_app(args.db, ROOT / "website")
    try:
        for url in args.urls:
            runs = [render(app, url) for _ in range(max(1, args.repeat))]
            status, body, _ = runs[0]
            print(f"{url}\t{status}\t{len(body)} bytes\t{1000 * mean(run[2] for run in runs):.1f} ms")
            if args.save:
                args.save.mkdir(parents=True, exist_ok=True)
                (args.save / f"{urlsplit(url).path.strip('/').replace('/', '_') or 'index'}.html").write_bytes(body)
    finally:
        app.close()


if __name__ == "__main__":
    main()

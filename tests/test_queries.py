#!/usr/bin/env python3
"""Run every ```sql block and every claim check in catalog/**/*.md.

A ```sql block fails on an error or on no rows. A claim check is an HTML
comment beside a claim whose text, from its first SELECT or WITH on, is a
query that returns the rows contradicting the claim (the convention the
catalog grader reads); it fails on an error or on any row.

The queries read the published URLs. Set QUERY_DATA_DIR to a local build
(for example ../work/publish) to run them against local files
before publishing: each published URL whose file exists in that directory is
rewritten to it, and the others still read the bucket (a sync rebuilds only
the partitions that changed). The every-year S3 glob is replaced by the list
of every partition in tools/build_report.json, each local where it exists.

Marker before a fence, on its own line:
    <!-- query: no-rows -->   the query may return no rows
Some docs also make claims of the form "this returns 0"; a block whose
first result cell is 0 is accepted only when the prose just before the
fence says "returns 0".

Skips (exit 0) when duckdb is not installed, so the light CI job still runs
the structural gates; the scheduled docs-check workflow installs it.

    python3 tests/test_queries.py
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = "https://data.source.coop/portolan-mirrors/usgs-comcat/"
URL = re.compile(re.escape(PUBLIC) + r"[^'\"\s)]+")
# The every-year glob the docs read through the S3 endpoint.
GLOB = ("'s3://us-west-2.opendata.source.coop/portolan-mirrors/usgs-comcat/"
        "events/*/*/*.parquet'")
FENCE = re.compile(r"```sql\n(.*?)```", re.S)
COMMENT = re.compile(r"<!--(.*?)-->", re.S)
CLAIM_SQL = re.compile(r"\b(SELECT|WITH)\b", re.I)

try:
    import duckdb
except ImportError:
    print("skip  duckdb is not installed")
    raise SystemExit(0)


def blocks():
    for md in sorted((ROOT / "catalog").rglob("*.md")):
        text = md.read_text()
        for m in FENCE.finditer(text):
            before = text[:m.start()].rstrip().splitlines()[-1:] or [""]
            yield md.relative_to(ROOT), m.group(1), before[0]


def claims():
    for md in sorted((ROOT / "catalog").rglob("*.md")):
        for m in COMMENT.finditer(md.read_text()):
            hit = CLAIM_SQL.search(m.group(1))
            if hit:
                yield md.relative_to(ROOT), m.group(1)[hit.start():].strip()


def partition_list(base: Path) -> str:
    """Every partition in tools/build_report.json as a DuckDB list literal:
    the local file where the build has one, the published URL otherwise."""
    sys.path.insert(0, str(ROOT / "tools"))
    import build_data

    report = json.loads((ROOT / "tools" / "build_report.json").read_text())["events"]
    out = []
    for y in sorted(report["partitions"]):
        rel = f"events/{build_data.part_rel(y)}"
        out.append(str(base / rel) if (base / rel).exists() else PUBLIC + rel)
    return "[" + ", ".join("'" + p.replace("'", "''") + "'" for p in out) + "]"


def localize(sql: str, local: str | None) -> str:
    if not local:
        return sql
    base = Path(local).resolve()
    # A sync's publish dir holds only the rebuilt partitions, so the glob
    # becomes the full list, local where rebuilt.
    if GLOB in sql:
        sql = sql.replace(GLOB, partition_list(base))

    def swap(m: re.Match) -> str:
        rel = m.group(0)[len(PUBLIC):]
        path = base / rel
        if not path.exists():
            return m.group(0)
        return str(path) + ("/" if rel.endswith("/") else "")

    return URL.sub(swap, sql)


def main() -> int:
    local = os.environ.get("QUERY_DATA_DIR")
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs")
    failures = 0
    n = 0
    for path, sql, before in blocks():
        n += 1
        sql = localize(sql, local)
        try:
            # DuckDB parses the block itself, so a ';' inside a string or a
            # comment is fine; the result is that of the last statement.
            rows = None
            for stmt in con.extract_statements(sql):
                rows = con.execute(stmt).fetchall()
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL  {path}: {exc}".splitlines()[0])
            failures += 1
            continue
        if not rows and "query: no-rows" not in before:
            print(f"FAIL  {path}: no rows\n{sql}")
            failures += 1
            continue
        zero = "returns 0" in before
        if zero and rows[0][0] != 0:
            print(f"FAIL  {path}: the prose says this returns 0, it returned {rows[0][0]}")
            failures += 1
            continue
        # A single count that comes back 0 is an empty result in disguise.
        if not zero and len(rows) == 1 and len(rows[0]) == 1 and rows[0][0] in (0, None):
            print(f"FAIL  {path}: the single value is {rows[0][0]}; mark it 'returns 0' "
                  "if that is the documented answer")
            failures += 1
            continue
        print(f"ok    {path}: {len(rows)} row(s), first {rows[0] if rows else None}")
    for path, sql in claims():
        n += 1
        sql = localize(sql, local)
        try:
            rows = None
            for stmt in con.extract_statements(sql):
                rows = con.execute(stmt).fetchall()
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL  {path} claim check: {exc}".splitlines()[0])
            failures += 1
            continue
        if rows:
            print(f"FAIL  {path} claim check returned {len(rows)} contradicting row(s), "
                  f"first {rows[0]}\n{sql}")
            failures += 1
            continue
        print(f"ok    {path}: claim holds")
    print(f"{n} queries and claim checks, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

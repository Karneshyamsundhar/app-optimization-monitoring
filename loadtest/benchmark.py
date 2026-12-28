"""Measure what each optimization contributes: python -m loadtest.benchmark

Runs the same load four times, adding one optimization each time, and writes the results
to docs/. It drops and creates indexes, so point DATABASE_URL at a disposable database
filled by `python -m db.setup`.
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import psycopg
from redis import Redis

from app.config import get_settings
from db.setup import create_indexes

DOCS = Path(__file__).parent.parent / "docs"
PORT = 8099
STAGES = [
    # name, module, indexes, cache
    ("Baseline", "baseline.main", False, False),
    ("+ SQL indexes", "baseline.main", True, False),
    ("+ Refactored queries", "app.main", True, False),
    ("+ Redis cache", "app.main", True, True),
]
EXPLAIN = {
    "Orders of one customer": """
        SELECT * FROM orders WHERE customer_id = 42 ORDER BY created_at DESC, id DESC LIMIT 21""",
    "Items of one order": "SELECT * FROM order_items WHERE order_id = 4242",
    "Customer by email": "SELECT id FROM customers WHERE lower(email) = 'customer42@example.com'",
}


def drop_indexes(db: psycopg.Connection) -> None:
    sql = (Path(__file__).parent.parent / "db/indexes.sql").read_text()
    for name in re.findall(r"IF NOT EXISTS (\w+)", sql):
        db.execute(f"DROP INDEX IF EXISTS {name}")


def explain(db: psycopg.Connection) -> dict[str, dict]:
    plans = {}
    for name, sql in EXPLAIN.items():
        db.execute(sql)  # warm up, so both runs read from memory
        plan = db.execute(f"EXPLAIN (ANALYZE, FORMAT JSON) {sql}").fetchone()[0][0]
        scans = []

        def walk(node: dict, scans: list = scans) -> None:
            if "Scan" in node["Node Type"] and "Relation Name" in node:
                scans.append(node["Node Type"])
            for child in node.get("Plans", []):
                walk(child)

        walk(plan["Plan"])
        plans[name] = {"scan": ", ".join(scans), "ms": round(plan["Execution Time"], 3)}
    return plans


def run_load(module: str, cache: bool, users: int, seconds: int) -> dict[str, dict]:
    base = f"http://127.0.0.1:{PORT}"
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", f"{module}:create_app", "--factory"]
        + ["--port", str(PORT), "--log-level", "warning"],
        env={**os.environ, "CACHE_ENABLED": str(cache)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(f"{base}/customers/1/summary", timeout=5)
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("The server did not start.")
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(
                [sys.executable, "-m", "locust", "-f", "loadtest/locustfile.py", "--headless"]
                + ["--host", base, "-u", str(users), "-r", str(users), "-t", f"{seconds}s"]
                + ["--csv", f"{folder}/r", "--only-summary", "--loglevel", "ERROR"]
                + ["--exit-code-on-error", "0", "--stop-timeout", "10"],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            with open(f"{folder}/r_stats.csv") as file:
                return {
                    row["Name"]: {
                        "requests": int(row["Request Count"]),
                        "failures": int(row["Failure Count"]),
                        "rps": round(float(row["Requests/s"]), 1),
                        "p50": float(row["50%"]),
                        "p95": float(row["95%"]),
                    }
                    for row in csv.DictReader(file)
                }
    finally:
        server.terminate()
        server.wait()


def write_report(results: dict, users: int, seconds: int) -> None:
    stages = results["stages"]
    names = list(stages)
    lines = [
        f"Load: {users} users at once for {seconds} s per stage. "
        f"Data: {results['orders']:,} orders. Times are in milliseconds.",
        "",
        "| Stage | Requests/s | Median | p95 | Failed |",
        "|---|---:|---:|---:|---:|",
    ]
    for name in names:
        total = stages[name]["Aggregated"]
        lines.append(
            f"| {name} | {total['rps']} | {total['p50']:.0f} | {total['p95']:.0f} "
            f"| {total['failures']} |"
        )
    lines += ["", "p95 by endpoint:", "", "| Endpoint | " + " | ".join(names) + " |"]
    lines.append("|---|" + "---:|" * len(names))
    for endpoint in sorted(e for e in stages[names[0]] if e != "Aggregated"):
        cells = [f"{stages[n][endpoint]['p95']:.0f}" for n in names]
        lines.append(f"| {endpoint} | " + " | ".join(cells) + " |")
    lines += ["", "Query plans (`EXPLAIN ANALYZE`):", ""]
    lines += ["| Query | Without indexes | With indexes |", "|---|---|---|"]
    for query in EXPLAIN:
        cells = [
            f"{results['plans'][key][query]['scan']}, {results['plans'][key][query]['ms']} ms"
            for key in ("before", "after")
        ]
        lines.append(f"| {query} | " + " | ".join(cells) + " |")
    (DOCS / "results.md").write_text("\n".join(lines) + "\n")

    figure, axes = plt.subplots(1, 2, figsize=(11, 3.6))
    for axis, key, title in (
        (axes[0], "p95", "p95 response time in ms (lower is better, log scale)"),
        (axes[1], "rps", "Requests per second (higher is better)"),
    ):
        values = [stages[n]["Aggregated"][key] for n in names]
        bars = axis.barh(names, values, color="#2b6f8f", height=0.6)
        axis.bar_label(bars, fmt="{:,.0f}", padding=4)
        axis.invert_yaxis()
        axis.set_title(title, fontsize=10, loc="left")
        axis.spines[["top", "right"]].set_visible(False)
        axis.margins(x=0.15)
    axes[0].set_xscale("log")
    figure.tight_layout()
    figure.savefig(DOCS / "benchmark.png", dpi=150)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--users", type=int, default=20)
    parser.add_argument("--seconds", type=int, default=30)
    args = parser.parse_args()
    settings = get_settings()
    results: dict = {"stages": {}, "plans": {}}

    with (
        psycopg.connect(settings.database_url, autocommit=True) as db,
        Redis.from_url(settings.redis_url) as redis,
    ):
        results["orders"] = db.execute("SELECT count(*) FROM orders").fetchone()[0]
        drop_indexes(db)
        db.execute("VACUUM ANALYZE")
        results["plans"]["before"] = explain(db)
        for name, module, indexes, cache in STAGES:
            if indexes:
                create_indexes(db)
                db.execute("VACUUM ANALYZE")
                results["plans"].setdefault("after", explain(db))
            for key in [*redis.scan_iter("summary:*"), *redis.scan_iter("top-products:*")]:
                redis.delete(key)
            results["stages"][name] = run_load(module, cache, args.users, args.seconds)
            print(name, results["stages"][name]["Aggregated"], flush=True)

    DOCS.mkdir(exist_ok=True)
    (DOCS / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    write_report(results, args.users, args.seconds)


if __name__ == "__main__":
    main()

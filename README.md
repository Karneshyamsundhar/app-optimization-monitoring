# Application Optimization and Monitoring

A store API made fast, then watched. It has a slow "before" version and an optimized "after" version with the same endpoints, so every improvement is measured under the same load.

**Live demo:** https://app-optimization-demo.onrender.com (compare both versions yourself)

The page opens at once. Its free server sleeps when idle, so the first action can take up to a minute.

**Stack:** Python, FastAPI, PostgreSQL, Redis, Locust, Prometheus, Grafana, pytest, Docker, GitHub Actions

**Result: p95 response time fell from 4,800 ms to 7 ms** with 20 users at once and 200,000 orders.

![Response time and throughput after each optimization](docs/benchmark.png)

## How it works

```mermaid
flowchart LR
  R[Request] --> L[Log and time it] --> C{In Redis?}
  C -- Yes --> A[Response]
  C -- No, or Redis is down --> P[(PostgreSQL)] --> S[Save in Redis for 60 s] --> A
  L -. metrics .-> M[Prometheus] --> G[Grafana and alerts]
```

Only the customer summary and the top products report are cached. Order lists always come from PostgreSQL.

## What was slow, and the fix

| Problem found by profiling | Fix |
|---|---|
| Filters and foreign keys had no index, so each query read the whole table | [Five indexes](db/indexes.sql), each for a specific query |
| A page of 20 orders ran 101 or more queries (N+1) | [One query](app/store.py) that returns orders with their items |
| The order total was calculated by copied code in three places | One shared SQL definition of an order; totals are summed in SQL |
| The top products report was recalculated for every visitor | [Redis cache](app/cache.py), up to 60 seconds old |

## Benchmark

Load: 20 users at once for 30 s per stage. Data: 200,000 orders. Times are in milliseconds.

| Stage | Requests/s | Median | p95 | Failed |
|---|---:|---:|---:|---:|
| Baseline | 6.6 | 2500 | 4800 | 0 |
| + SQL indexes | 69.6 | 57 | 240 | 0 |
| + Refactored queries | 83.8 | 14 | 170 | 0 |
| + Redis cache | 97.5 | 3 | 7 | 0 |

p95 by endpoint:

| Endpoint | Baseline | + SQL indexes | + Refactored queries | + Redis cache |
|---|---:|---:|---:|---:|
| Customer summary | 3100 | 120 | 47 | 6 |
| Orders by customer | 4400 | 230 | 52 | 6 |
| Orders by status | 5700 | 290 | 54 | 7 |
| Place an order | 2000 | 100 | 86 | 9 |
| Top products | 2600 | 270 | 300 | 4 |

Query plans (`EXPLAIN ANALYZE`):

| Query | Without indexes | With indexes |
|---|---|---|
| Orders of one customer | Seq Scan, 12.984 ms | Bitmap Heap Scan, 0.023 ms |
| Items of one order | Seq Scan, 17.766 ms | Index Scan, 0.008 ms |
| Customer by email | Seq Scan, 5.477 ms | Index Scan, 0.007 ms |

**How to read this:** the baseline was written to be slow, with common mistakes, so the numbers show what each fix does and are not a claim about a production system. The app, database and load generator shared one 2-core machine. Users pause 0.1 to 0.3 seconds between requests, which caps this test near 100 requests per second, so the last stages could handle more than shown.

## Bugs fixed

[tests/test_regressions.py](tests/test_regressions.py) has a test for each case that failed in the baseline:

- `page=0` or an unknown status crashed or returned nonsense
- The summary of a customer without orders divided by zero
- Orders for unknown customers or products crashed
- Orders with a quantity of zero or less were accepted or crashed
- Two buyers could both buy the last item

CI runs these tests against both versions: all must fail on the baseline and pass on the optimized app.

## Monitoring

- **Logs:** one JSON line per request, with an ID, duration, status, and the number and time of database queries. Queries over 200 ms are logged too, without personal data.
- **Metrics:** request time and count per route, query time, and cache hits, misses and errors, at `/metrics`
- **Dashboard:** [Grafana](monitoring/grafana/dashboards/store-api.json) is set up automatically
- **Alerts:** API down, over 5% errors, p95 over 500 ms, Redis failing ([rules](monitoring/prometheus/alerts.yml)). They show in Prometheus; add Alertmanager to send messages.
- **Health:** `/health` returns 503 if the database is down, and `degraded` if only Redis is

The dashboard during a load test in CI, with 20 users:

![Grafana dashboard with requests, response times, failures, cache hits and queries](docs/dashboard.png)

## Run it

```bash
docker compose up --build
```

This creates 200,000 sample orders and starts everything on your computer: the API on port 8000 (Swagger at `/docs`), Grafana on 3000 and Prometheus on 9090.

To run the tests and the benchmark, you need Python 3.12 or later:

```bash
pip install -r requirements-dev.txt
docker compose up --detach postgres redis
docker compose exec postgres createdb -U store store_test

pytest
pytest tests/test_regressions.py --target baseline   # see the original bugs

python -m db.setup              # recreates the sample data
python -m loadtest.benchmark    # about 2.5 minutes; updates docs/
```

## Hosted demo

![The demo page comparing time and query counts for both versions](docs/demo.png)

[demo/](demo) runs both versions, PostgreSQL and Redis in one small container with 20,000 orders. It is read-only and resets on restart. That suits a free host, not production. Render deploys it after CI passes.

## Trade-offs

- **Cached data can be up to 60 seconds old.** A new order clears that customer's summary at once, but the top products report waits for the timeout.
- **Indexes slow down writes slightly** and use disk space, so there is one only where a query needs it.
- **Redis is optional at run time.** If it fails, the API skips it for 5 seconds at a time and reads from PostgreSQL.
- There is no sign-in, because the project is about performance. Do not expose it as it is.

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

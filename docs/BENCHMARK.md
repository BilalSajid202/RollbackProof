# Benchmark record

Reference fixture of SRS section 8: two releases, 10 migrations, 100 rows and three probes, schema first with rollback. That is four cells
and 12 probe runs. Fixture revision `19a1bbba2ca47fb6`.

| Measurement | Budget | Observed | Result |
| --- | --- | --- | --- |
| `plan`, p95 of 30 runs after 5 warm-ups | 2 s | 0.72 s (median 0.48 s) | Pass |
| SQLite matrix, slowest of 3 runs | 120 s | 8.4 s (median 7.0 s) | Pass |
| PostgreSQL 15 matrix, slowest of 3 runs | none | 14.4 s (median 14.3 s) | Recorded |

The largest single process, apart from the isolated ones, used 22 MiB.

**Environment.** Intel Core i7-8650U (4 cores), container limited to 4 CPUs, Linux 6.18 under WSL 2, CPython 3.12.16, SSD, measured on
2026-12-26. The specification asks for 16 GiB of memory. This machine offered 8 GiB to Linux, so the reference measurement on a
four-core machine with 16 GiB is still open.

**Repeat it** inside a development container on an idle machine: `python tools/benchmark.py plan`, then `sqlite`, then `postgres`.

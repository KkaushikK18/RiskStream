# Phase 9.6 | Broker pipeline experiments

Each experiment starts one worker, one relay and one sink. The rate includes time
to drain after scheduled input. Lag is the peak sampled sum across partitions.
A complete result means delivery checks passed within the drain allowance.
Use in-window completions and lag trends to assess whether the worker kept up.

| Evidence | Offered/s | Send seconds | Worker hold (s) | Delivered in window | Final deliveries | Effective/s | End-to-end p50 / p95 / p99 (ms) | Peak scoring / sink lag | Peak pending | Tail (s) | Status |
|---|---:|---:|---:|---:|---:|---:|---|---|---:|---:|---|
| [IEEE-CIS 29f2c385c92a](20261229T162701Z-ieee-29f2c385c92a/stream.json) | 5 | 60 | 0 | — | 300 | 5.0 | 164.61 / 258.2 / 281.87 | 5 / 5 | 2 | 0 | Complete |
| [PaySim 9d030e5e1eba](20261229T162840Z-paysim-9d030e5e1eba/stream.json) | 5 | 60 | 0 | 300 | 300 | 5.0 | 166.32 / 273.52 / 297.04 | 6 / 5 | 1 | 0 | Complete |
| [IEEE-CIS 84f07f5d22f8](20261229T163035Z-ieee-84f07f5d22f8/stream.json) | 10 | 60 | 10 | 598 | 600 | 9.991 | 195.76 / 8855.92 / 11342.25 | 107 / 24 | 6 | 0.053 | Complete |
| [PaySim 8cde0d3cb836](20261229T163211Z-paysim-8cde0d3cb836/stream.json) | 25 | 60 | 0 | — | — | — | — | — | — | — | resource exhaustion: paging burst of 5893 pages/s averaged over 10 s (limit 5000) |
| [IEEE-CIS e16ebfd014e5](20261229T163333Z-ieee-e16ebfd014e5/stream.json) | 25 | 60 | 0 | 1498 | 1500 | 24.919 | 178.84 / 394.04 / 579.2 | 27 / 25 | 7 | 0.195 | Complete |
| [PaySim a7888b9c5e81](20261229T163513Z-paysim-a7888b9c5e81/stream.json) | 25 | 60 | 0 | 1489 | 1500 | 24.861 | 272.78 / 576.83 / 658.79 | 30 / 28 | 6 | 0.336 | Complete |

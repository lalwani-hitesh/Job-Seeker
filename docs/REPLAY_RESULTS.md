# Replay results (generated)

Command: `python -m jobbroker.replay data/01a_trace.csv --compare` (seed 42, simulated clock, ~10 s).

## Data quality

- rows read: 494, unreadable: 0
- timestamps with a non-UTC offset (converted): 15
- rows out of time order (sorted): 15

submitted 478, duplicates collapsed 14, rejected 2
  rejected: line 88 (nlp, 3 GPUs): gpus must be one of (1, 2, 4, 8)
  rejected: line 393 (nlp, 16 GPUs): gpus must be one of (1, 2, 4, 8)

## Comparison

| scenario | total $ | wasted % | p50 wait | p95 wait | max wait | <=10 min | restarts |
|---|---:|---:|---:|---:|---:|---:|---:|
| A  fair-share + spot (default) | 3485.63 | 39% | 6.0 | 64.1 | 69.2 | 69% | 6 |
| B  FIFO + priority + spot | 3502.11 | 39% | 6.0 | 64.1 | 69.2 | 70% | 6 |
| C  fair-share, no spot | 3605.90 | 38% | 5.5 | 64.5 | 72.7 | 70% | 0 |
| D  FIFO, no spot | 3654.67 | 39% | 5.5 | 62.7 | 67.1 | 71% | 0 |
| F  fair-share + spot, big nodes never (smallest node that fits) | 3138.99 | 33% | 7.0 | 131.6 | 146.2 | 61% | 4 |
| F  fair-share + spot, big nodes from 3 nodes | 3682.10 | 42% | 5.3 | 64.7 | 78.0 | 71% | 2 |
| E  fair-share + spot, idle=0 min | 3332.54 | 36% | 6.0 | 71.0 | 88.3 | 69% | 3 |
| E  fair-share + spot, idle=2 min | 3336.81 | 37% | 6.0 | 71.0 | 88.3 | 68% | 2 |
| E  fair-share + spot, idle=10 min | 3522.22 | 39% | 5.3 | 65.5 | 75.5 | 69% | 3 |
| E  fair-share + spot, idle=20 min | 3759.10 | 42% | 5.1 | 63.6 | 69.0 | 70% | 6 |

## Detail

### A  fair-share + spot (default)

| team | jobs | wait p50 (min) | p90 | p95 | max | started <=10 min |
|---|---:|---:|---:|---:|---:|---:|
| forecast | 63 | 0.0 | 7.0 | 18.6 | 22.1 | 92% |
| nlp | 80 | 4.5 | 7.8 | 10.5 | 22.2 | 92% |
| platform | 24 | 0.0 | 22.2 | 48.2 | 49.2 | 88% |
| speech | 56 | 6.2 | 21.0 | 26.0 | 29.6 | 88% |
| vision | 255 | 7.7 | 64.1 | 66.1 | 69.2 | 51% |
| ALL | 478 | 6.0 | 57.8 | 64.1 | 69.2 | 69% |

| team | GPU-hours | busy $ | idle (held) $ | overhead share $ | total $ |
|---|---:|---:|---:|---:|---:|
| forecast | 168.8 | 164.30 | 240.77 | 13.39 | 418.46 |
| nlp | 366.1 | 387.57 | 225.20 | 31.59 | 644.36 |
| platform | 192.8 | 199.24 | 407.22 | 16.24 | 622.69 |
| speech | 990.9 | 970.37 | 29.35 | 79.09 | 1078.81 |
| vision | 390.0 | 401.57 | 287.01 | 32.73 | 721.30 |
| **all** | 2108.7 | 2123.05 | 1189.54 | 173.03 | **3485.63** |

wasted share of bill (idle + overhead): **39%** · nodes launched: 174 · peak nodes: 10 · launch failures: 6 · capacity errors: 31 · spot interruptions: 6 · jobs restarted: 6 · ends at 2025-03-09T19:10:20Z

### B  FIFO + priority + spot

| team | jobs | wait p50 (min) | p90 | p95 | max | started <=10 min |
|---|---:|---:|---:|---:|---:|---:|
| forecast | 63 | 0.0 | 7.0 | 18.6 | 22.1 | 94% |
| nlp | 80 | 4.5 | 7.8 | 10.5 | 22.9 | 92% |
| platform | 24 | 0.0 | 22.2 | 48.2 | 49.2 | 88% |
| speech | 56 | 6.2 | 21.0 | 22.8 | 29.6 | 88% |
| vision | 255 | 7.7 | 64.1 | 66.5 | 69.2 | 51% |
| ALL | 478 | 6.0 | 57.8 | 64.1 | 69.2 | 70% |

| team | GPU-hours | busy $ | idle (held) $ | overhead share $ | total $ |
|---|---:|---:|---:|---:|---:|
| forecast | 168.8 | 164.30 | 259.52 | 13.39 | 437.21 |
| nlp | 366.1 | 387.57 | 225.20 | 31.59 | 644.36 |
| platform | 192.8 | 199.24 | 407.22 | 16.24 | 622.69 |
| speech | 990.9 | 970.37 | 29.35 | 79.09 | 1078.81 |
| vision | 390.0 | 401.57 | 284.74 | 32.73 | 719.03 |
| **all** | 2108.7 | 2123.05 | 1206.02 | 173.03 | **3502.11** |

wasted share of bill (idle + overhead): **39%** · nodes launched: 174 · peak nodes: 10 · launch failures: 6 · capacity errors: 31 · spot interruptions: 6 · jobs restarted: 6 · ends at 2025-03-09T19:10:20Z

### C  fair-share, no spot

| team | jobs | wait p50 (min) | p90 | p95 | max | started <=10 min |
|---|---:|---:|---:|---:|---:|---:|
| forecast | 63 | 0.0 | 7.2 | 14.1 | 22.9 | 94% |
| nlp | 80 | 4.7 | 7.8 | 17.6 | 29.6 | 91% |
| platform | 24 | 0.0 | 5.4 | 5.6 | 7.2 | 100% |
| speech | 56 | 6.3 | 16.0 | 29.1 | 53.5 | 88% |
| vision | 255 | 7.7 | 64.0 | 67.3 | 72.7 | 51% |
| ALL | 478 | 5.5 | 56.7 | 64.5 | 72.7 | 70% |

| team | GPU-hours | busy $ | idle (held) $ | overhead share $ | total $ |
|---|---:|---:|---:|---:|---:|
| forecast | 166.8 | 177.45 | 213.19 | 14.96 | 405.61 |
| nlp | 365.6 | 389.99 | 217.83 | 32.88 | 640.70 |
| platform | 192.8 | 206.90 | 395.71 | 17.44 | 620.06 |
| speech | 985.6 | 1049.23 | 37.54 | 88.47 | 1175.24 |
| vision | 381.4 | 409.42 | 320.36 | 34.52 | 764.30 |
| **all** | 2092.4 | 2232.99 | 1184.64 | 188.27 | **3605.90** |

wasted share of bill (idle + overhead): **38%** · nodes launched: 165 · peak nodes: 10 · launch failures: 6 · capacity errors: 33 · spot interruptions: 0 · jobs restarted: 0 · ends at 2025-03-09T19:09:48Z

### D  FIFO, no spot

| team | jobs | wait p50 (min) | p90 | p95 | max | started <=10 min |
|---|---:|---:|---:|---:|---:|---:|
| forecast | 63 | 0.0 | 7.2 | 8.0 | 20.1 | 95% |
| nlp | 80 | 4.5 | 7.7 | 7.9 | 22.9 | 95% |
| platform | 24 | 0.0 | 16.4 | 42.4 | 43.4 | 88% |
| speech | 56 | 6.2 | 14.5 | 20.5 | 53.5 | 89% |
| vision | 255 | 7.7 | 60.3 | 64.7 | 67.1 | 51% |
| ALL | 478 | 5.5 | 53.5 | 62.7 | 67.1 | 71% |

| team | GPU-hours | busy $ | idle (held) $ | overhead share $ | total $ |
|---|---:|---:|---:|---:|---:|
| forecast | 166.8 | 177.53 | 231.22 | 14.81 | 423.56 |
| nlp | 365.6 | 390.28 | 215.51 | 32.56 | 638.35 |
| platform | 192.8 | 205.36 | 433.46 | 17.13 | 655.95 |
| speech | 985.6 | 1049.23 | 37.54 | 87.53 | 1174.31 |
| vision | 381.4 | 408.87 | 319.53 | 34.11 | 762.51 |
| **all** | 2092.4 | 2231.26 | 1237.26 | 186.15 | **3654.67** |

wasted share of bill (idle + overhead): **39%** · nodes launched: 160 · peak nodes: 10 · launch failures: 6 · capacity errors: 28 · spot interruptions: 0 · jobs restarted: 0 · ends at 2025-03-09T19:10:36Z


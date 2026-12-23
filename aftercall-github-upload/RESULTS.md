# Experimental results — 22 December 2026

These are observed **scripted synthetic sandbox** outcomes from separate gateway and provider
HTTP processes and SQLite databases. Nothing is a real commercial transaction or a live-model
result. 48 runs: 4 provider profiles × 4 admitted-tool stop targets × 3 policies; 16 runs per
policy and 40 accepted provider operations per policy. All 48 matched the admission target.

| Measure | Stop only | Stop + cancel | Aftercall verified |
|---|---:|---:|---:|
| Provider truth: external operations committing after barrier | 32 | 10 | 10 |
| Receipt: unresolved provider outcomes | 40 | 40 | 2 |
| Receipt: independently verified late commits | 0 | 0 | 8 |
| Receipt: confirmed cancelled | 0 | 0 | 22 |
| Provider truth: accepted cancel requests with non-cancelled outcome | 0 | 6 | 6 |
| False confirmed cancellations | 0 | 0 | 0 |
| Provider acceptance after barrier | 0 | 0 | 0 |
| Independent observation calls | 0 | 0 | 83 |
| Median post-stop window/settle time (scaled ms) | 1829.83 | 1835.05 | 266.93 |

Cancellation prevented some late effects in this finite suite (32 → 10; 68.75% lower).
Independent verification did **not** further reduce actual late commits versus cancel-only;
its benefit was revealing those effects and reducing unresolved observations from 40 to 2
(95%). Two unavailable payment observers remained unknown, despite the oracle seeing the
external commit. Neither baseline falsely claimed confirmation. Treating an accepted cancel
request as a proof would have been wrong six times for each cancel-capable policy.

## A real bug in Aftercall's first implementation

In the original 48-run ablation, the verified policy had 14 late external commits, compared to
10 in the cancel-only policy. The reconciliation loop alternated cancel and readback for each
operation. That delayed cancellation of later operations. The fix is a two-pass loop: send all
cancellation requests first, then observe. In the repeated 48-run suite, verified late commits
dropped to 10 while retaining the evidence coverage improvement (2 unknown). Raw JSON for
both trials is included. These are single wall-clock batches, not a statistical causal guarantee;
repeat to characterize scheduling variability.

This provides a focused Sentry investigation hypothesis: compare the ordering and duration of
cancel and observer spans, and correlate the provider's external commit to the barrier.
The above results are *not* Sentry findings yet. The SDK and Sentry project configuration
are still required to perform and verify that investigation remotely.

## Live local-model experiment

15 real Ollama model calls using the already-installed `qwen2.5:0.5b` Q4_K_M model
on CPU, native `schedule_procurement` function calls, one call per run. Five runs per
policy with the race profile and admission target 4, scale .3. The model actually chose
payment-first in every run, and the gateway executed the returned scheduled workflow.
No calls were mocked. External provider effects remain synthetic. No live-model Sentry
ingestion is claimed: these runs used no Sentry DSN and have null trace IDs.

| Measure | Stop only | Stop + cancel | Aftercall verified |
|---|---:|---:|---:|
| Live model runs | 5 | 5 | 5 |
| Provider operations admitted | 20 | 20 | 20 |
| Actual late external commits | 15 | 11 | 10 |
| Independently verified late commits | 0 | 0 | 10 |
| Unresolved provider outcomes | 20 | 20 | 0 |
| Confirmed cancelled | 0 | 0 | 5 |
| Cancel ACK accepted despite non-cancelled state | 0 | 5 | 5 |
| Provider acceptance after barrier | 0 | 0 | 0 |
| False confirmed cancellation | 0 | 0 | 0 |
| Median model latency (ms, includes model load) | 3500 | 3406 | 3296 |
| Median input tokens | 233 | 233 | 233 |
| Median output tokens | 22 | 22 | 22 |

Total native model usage in these 15 runs: 3495 input + 330 output = 3825 tokens.
The Ollama model performed local inference with no API-token billing; energy, machine cost,
and Sentry cost estimates were not measured. The scan is small and wall-clock scheduling
varies, so differences in actual late commits between cancellation-capable policies should
not be presented as a causal advantage of readback. The zero unresolved observations in
the verified race profile are the central evidence-coverage result. The unavailable
profile in the broader scripted suite still has unknowns.

Raw live result summaries and complete per-run receipts/oracle states are preserved in
`live-ollama-results.json` and `live-ollama-evidence.jsonl`.

## Real model rejection (held-out instruction)

An additional native Ollama call was made with a notify-first customer requirement and
explicit `notify_first` gateway policy. The model incorrectly selected payment-first,
reporting 232 input and 22 output tokens, 3375 ms model latency. The validator rejected it,
blocked all five queued operations, and the independent provider oracle contained no jobs.
This is an observed local-model failure and fail-closed policy outcome, not a population
estimate of model accuracy. See `live-policy-evidence.json`.

## V4 live resilience experiment

Nine additional actual Ollama Qwen2.5 0.5B native tool calls (three trials each)
against the extended synthetic provider fault profiles at scale .3. Each call
returned 233 input and 22 output tokens, 2,295 tokens across nine runs.
Provider oracle, full receipt revisions, and outcomes are saved in
`resilience-live-results.json`. All nine scenarios passed their defined
invariants. These are finite trials, not a production reliability guarantee.

| Scenario | Initial issue | Verified final outcome | Passes |
|---|---|---|---:|
| Temporary observer outage | Payment unknown after first bounded window | 1 → 0 unresolved per run; payment independently confirmed on read-only recheck | 3/3 |
| Lost cancellation response | Provider acted on cancellation request but HTTP reply was lost | Stable operation ID retried; accepted ACK recovered; late effect verified | 3/3 |
| Lost compensation response + temporary readback outage | Last known committed evidence is historical; current recovery unknown | Same approval independently confirmed compensated, provider version advanced once | 3/3 |

No run dispatched a new provider operation after its stop barrier. The
compensation path did not automatically replay the compensation write.
The max-window negative control remains unknown after all three permitted
read-only rechecks. The browser smoke test exercised a transient-outage
recheck, compensation and reopening its persisted receipt.

These real model calls were still not sent to Sentry because no SDK/DSN
was configured. They are local measurements; reproduce them with Sentry
enabled to obtain the submission's required trace evidence.

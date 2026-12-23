# Aftercall — post-cancellation reconciliation

**Verify what your agents actually changed.**

Stopping an AI agent is not equivalent to stopping effects that another system already accepted.
Aftercall is a **local sandbox** for finding, reconciling and safely compensating those effects.

[Read the Sentry challenge submission](https://dev.to/harshita445/i-stopped-my-ai-agent-its-payment-still-went-through-49pm) | [Watch the live demo](https://drive.google.com/file/d/1g2PV2Kde4Qd8V9SYZhQ8PhBI4whS6uT6/view)

![Aftercall architecture](docs/architecture.png)

## Run on Windows (Python 3.10+)

For a one-command local demo with an existing Ollama installation:

```powershell
python launch.py --local-ollama --open
```

The launcher copies only the selected local model into a temporary isolated
store (default `qwen2.5:0.5b`, no download), starts the two sandbox services,
and keeps them running until Ctrl+C. To use a different installed model add
`--model MODEL:TAG`. It does not configure or log your Sentry credentials.
For the real Sentry run, first install the SDK and add `--sentry`; if no DSN
is set, the launcher prompts privately in your terminal.

Open two terminals in this folder:

```powershell
# Terminal 1
python provider.py
# Terminal 2
python app.py
```

Open http://127.0.0.1:8765. Pick **Late payment commitment**, **Scripted experiment**, and
**After 4 admitted tools**. Run the comparison. Click the Aftercall verified tab; watch the payment
move from pending to committed despite an accepted cancellation, shipment blocked, and notification
marked irreversible. Approve payment compensation only after seeing the committed receipt.
The provider's independent readback must say compensated for that to count.

The Effect topology is a locally bundled Three.js view of actual dispatch and
provider outcome timestamps. Drag to orbit, choose an operation to inspect,
and use the recorded event replay slider to step through the topology. Replay
is visual and read-only; the cancellation receipt below always shows the latest
verified state, not a historical reconstruction of every observer transition.

Three isolated policies use the same sandbox workflow:

* Stop only: deny subsequent tool dispatch, no external cancellation or observer.
* Stop + cancel: additionally ask the provider to cancel; ACK is explicitly not proof.
* Aftercall verified: additionally read the authoritative provider ledger through a separate role.

Historical telemetry identifiers retain the original `recall.*` namespace for trace compatibility. The project was renamed Aftercall after collecting the Sentry evidence.

## Architecture

```text
Agent/model -> gateway (SQLite dispatch intent + stop barrier)
                     | writer role
                     v
              provider HTTP process -> provider SQLite + async worker
                     ^
                     | observer role, scoped run/operation
              reconciliation -> cancellation receipt -> operator approval
```

Both services bind to localhost and have **different databases**. Provider work persists and
can complete independently of the agent process. The gateway persists intent before network I/O
and serializes admission and Stop with a lock. Intent is treated as uncertain after a crash rather
than blindly replayed. Provider idempotency keys bind run + tool + profile. A separate read
endpoint can fail even while the write worker succeeds. The experiment oracle is a third role
and is inaccessible to the policy's receipt logic. The local demo roles use known development
tokens by default; configure random tokens for serious local tests. This is not production auth.

The stop barrier is **single gateway process only**. A stop request may wait for an already
admitted HTTP call; the stored barrier timestamp is its linearization point, not the instant
of a UI click. A distributed/multi-gateway deployment would require a shared fencing contract.
The independent provider's state is simulated business truth, not a real banking system.
The two processes share a host clock. No real authorization, funds, email or shipment is sent.

Recovery requires stopped verified run, known committed reversible operation, same scoped
resource, exact provider version, and an explicit operator action. The provider atomically
validates version, approval expiry, and compensation ID in its own database. The receipt
reports compensated only after independent readback. Irreversible notifications require
manual review. A failed or uncertain compensation remains unsettled. Receipt JSON is not a
cryptographically signed proof.

## Real agent and Sentry (submission gate)

Install the optional SDK:

```powershell
python -m pip install -r requirements.txt
```

In each terminal, securely set the following environment variables (do not put secrets into
Git or the demo recording):

```powershell
$env:SENTRY_DSN = "<your Sentry project's DSN>"
$env:RECALL_MODEL = "<actual model ID>"
$env:RECALL_MODEL_URL = "<provider's full OpenAI-compatible /chat/completions URL>"
$env:RECALL_MODEL_PROVIDER = "openai"
# Set RECALL_API_KEY privately using your own provider's API key, if required.
```

An OpenAI-compatible model must support multiple function calls in one response. It chooses a
dependency-valid ordering from five specific sandbox functions; no arbitrary URLs, arguments or
shell calls are allowed. The gateway validates the complete plan before executing any calls.
This is a constrained batch-planning harness, not a general autonomous agent.

The native Ollama adapter instead uses `RECALL_MODEL_PROVIDER=ollama` and its
`/api/chat` endpoint. The model calls `schedule_procurement` with one of two
possible middle-action orders. The scheduler expands the actual native tool
call to a dependency-valid five-operation workflow. The deterministic
`RECALL_REQUIRED_ORDER` policy (default `payment_first`) rejects a conflicting
model choice before the gateway admits a provider operation. We measured an
actual model failure on the inverse ordering and verified zero external jobs.
The model's native call is distinct from the subsequent gateway tool execution
spans; the app does not claim the model directly emitted all five calls.

Restart both services; choose **Live model**. SDK 2.x manual spans track the actual model request,
actual tool executions, provider dispatch, external commit, barrier, cancel, observation and
recovery. Recorded token usage comes only from the real response. A trace propagates across
the localhost HTTP boundary, and run/operation IDs correlate asynchronous work.
Scripted experiments deliberately do not manufacture model/token spans. Inspect the AI Agents
dashboard, trace waterfall and Conversations in Sentry; verify model, tool and token data,
record trace IDs, screenshots and latency/cost as displayed. No claim of live telemetry success
until this is actually done.

Docs:
- https://docs.sentry.io/platforms/python/agent-tracing/manual-instrumentation/
- https://docs.sentry.io/product/agents/conversations/

## Evidence and experiments

```powershell
python -m unittest discover -s tests -v
python benchmark.py --scale .3 --output benchmark-results.json
# Optional, requires credentials and Sentry (incurs model requests):
python benchmark.py --live --scale 1 --repeat 5 --output live-results.json
# Reproduce our actual local-model experiment without external model APIs:
python benchmark.py --local-ollama --repeat 5 --scale .3 --output live-ollama-results.json --evidence live-ollama-evidence.jsonl
# Reproduce the model policy-rejection case:
python live_policy_evidence.py
```

The benchmark launches separate gateway and provider subprocesses with fresh database files.
It compares 4 provider profiles x 4 stop admission counts x 3 policies (48 runs); each run stops
after the given observed admission count, and the privileged oracle evaluates terminal truth.
Wall-clock scheduling is not deterministic, so admission mismatches are recorded. Timing at
scale .3 is scaled sandbox time, not a production latency measure. The live experiment is separate,
only the race profile at target four, and actual model outputs may choose a different order.

Metrics include actual and verified late commits, unknowns, confirmed cancellations, false
confirmed cancellations, cancellation ACKs that were not actually cancelled, dispatch after
barrier, provider checks and settle time. Do not present synthetic results as production outcomes.
Never label ACK-only results as falsely confirmed by this baseline; the metric demonstrates
what would go wrong if an application incorrectly treated ACK as proof.

## Submission status

Published December 23, 2026. The DEV article includes authenticated Sentry screenshots, trace IDs and the demo. The local source and public synthetic benchmark summaries are reproduced here. This is a human-directed project developed with AI assistance; AI-generated article content is disclosed on DEV.

## Known limits

No real financial operations, live model results or Sentry receipts are included in the scripted
benchmark. No secure multi-tenant authorization, cross-host consensus, full saga dependency
planner, callback ordering, production signed receipts or universal exactly-once semantics.
Polling is bounded; unresolved effects stay visible. No claim of first-ever recovery or rollback.

## V4 resilience and incident history

The dashboard now lists the 30 most recent locally persisted receipts, not
just the current comparison. For a stopped verified run with an unresolved
effect, **Recheck unknown effects** opens a fresh bounded read-only window
(maximum three). It does not reopen the dispatch barrier or resend a
cancellation/compensation. A temporary observer outage can therefore resolve
later, whereas a permanent outage remains unknown.

The additional provider profiles simulate a recoverable observer outage, a
lost cancellation response, and a lost compensation response plus temporary
observer unavailability. Cancellation retries have a three-attempt cap
and exponential backoff with a stable operation ID. An ambiguous compensation
is never replayed automatically: its durable approval is reconciled via
independent readback even after the original observation window or gateway
restart. The last evidence snapshot remains available, explicitly marked
historical when the current compensation outcome is unknown. A checksum on
new receipts provides consistency checking, not an authenticated signature.

```powershell
python resilience_benchmark.py --live --repeat 3 --output resilience-live-results.json
python receipt_check.py path-to-exported-receipt.json
```

The local gateway also rejects non-loopback Host headers, cross-origin
browser requests and non-JSON writes. This is defense in depth for the
local sandbox, not production authentication or multi-tenant authorization.

## Submission ingestion verification (requires your Sentry account)

After configuring the SDK/DSN and running a live benchmark, verify the traces
in the actual Sentry Agents and Traces dashboards. Alternatively the read-only
API verifier checks exact trace IDs, model/tool span types, reported token
counts and reconciliation spans using an org-read token:

```powershell
python verify_sentry.py --org YOUR_ORG --project YOUR_PROJECT --results live-ollama-results.json
```

The verifier prompts for a token if not already supplied privately as
`SENTRY_AUTH_TOKEN`. It writes a local verification file, does not modify
Sentry, and refuses results that lack actual SDK trace IDs. The API's
conversation route is experimental; dashboard inspection remains the fallback.

## Release candidate interface and local hardening

The incident workspace includes a responsive navigation rail, policy-specific
receipts, model usage, a focused human approval dialog, persisted history, and
recorded benchmark evidence (separate from current experiments). See
[RELEASE.md](RELEASE.md) for release checks, safeguards, deployment boundaries,
and the remaining Sentry submission gate.

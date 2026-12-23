<h1 align="center">Aftercall</h1>
<p align="center"><strong>Verify what your agents actually changed.</strong></p>
<p align="center">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" />
  <img alt="Sentry Agent Tracing" src="https://img.shields.io/badge/Sentry-Agent%20Tracing-362D59?style=flat-square&logo=sentry&logoColor=white" />
  <img alt="Ollama" src="https://img.shields.io/badge/Ollama-Local%20inference-333333?style=flat-square&logo=ollama&logoColor=white" />
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-Durable%20ledger-003B57?style=flat-square&logo=sqlite&logoColor=white" />
  <img alt="Three.js" src="https://img.shields.io/badge/Three.js-Effect%20replay-333333?style=flat-square&logo=threedotjs&logoColor=white" />
</p>
<p align="center">
  <a href="https://dev.to/harshita445/i-stopped-my-ai-agent-its-payment-still-went-through-49pm"><strong>Challenge submission</strong></a> &nbsp;·&nbsp;
  <a href="https://drive.google.com/file/d/1g2PV2Kde4Qd8V9SYZhQ8PhBI4whS6uT6/view">Current demo</a> &nbsp;·&nbsp;
  <a href="RESULTS.md">Experimental results</a> &nbsp;·&nbsp;
  <a href="RELEASE.md">Release notes</a>
</p>

---

## The problem

**Stopping an agent does not stop work an external service has already accepted.** A payment can commit after a cancellation acknowledgement. A notification can be irreversible. A network error can hide the actual outcome.

Aftercall is a working local research sandbox for post-cancellation reconciliation of tool-using agents. It distinguishes what was requested, what was acknowledged, what actually happened, and what can safely be recovered.

> This is a synthetic procurement provider with its own durable ledger and worker. No real funds, orders, notifications or shipments are sent.

## What Aftercall does

| Capability | How it works |
| :--- | :--- |
| **Stop barrier** | Serializes dispatch admission and stop in one gateway process; records intent before network I/O. |
| **Independent reconciliation** | Reads provider state through a separate scoped observer role. A cancellation ACK is not proof. |
| **Evidence-based receipt** | Distinguishes confirmed cancellations, late commits, irreversible and unknown effects. |
| **Human-approved recovery** | Compensates eligible committed operations with exact provider-version checks, then independently verifies the outcome. |
| **Resilience** | Retries lost cancellation responses with stable IDs; supports bounded read-only rechecks of unknown outcomes. |
| **Observable execution** | Sentry model, tool, provider and recovery spans; Three.js replay of recorded dispatch and outcome events. |

## Architecture

![Aftercall architecture](aftercall-github-upload/docs/architecture.png)

The gateway and provider are independent HTTP processes with separate SQLite databases. The provider's asynchronous job may finish even after stop. The policy cannot access the privileged experiment oracle; it must use the scoped read endpoint instead. Recovery validates the provider version, approval expiry and compensation ID atomically at the provider. Ambiguous recovery is not automatically replayed.

## Quick start

Clone the repository and enter the complete application directory (it currently contains the bundled UI and tests):

```powershell
git clone https://github.com/Harshita445/aftercall.git
cd aftercall/aftercall-github-upload
python launch.py --local-ollama --open
```

Requires Python 3.10+ and an existing Ollama installation with the installed default model `qwen2.5:0.5b`. Add `--model MODEL:TAG` for a different installed model. No model is downloaded by the launcher.

**Without a model**, open two terminals in that same directory:

```powershell
# Terminal 1
python provider.py
# Terminal 2
python app.py
```

Visit [localhost:8765](http://127.0.0.1:8765), select **Late payment commitment → Scripted experiment → After 4 admitted tools**, and run the comparison. Inspect the Aftercall verified receipt, use the recorded topology replay, approve compensation only for an eligible committed operation, and verify its provider readback.

## Experimental evidence

48 scripted sandbox runs: four provider profiles × four stop targets × three policies (16 runs and 40 admitted operations per policy).

| Observed metric | Stop only | Stop + cancel | Aftercall verified |
| :--- | ---: | ---: | ---: |
| Actual late commits | 32 | 10 | 10 |
| Unresolved provider outcomes | 40 | 40 | **2** |
| Independently verified late commits | 0 | 0 | **8** |
| Confirmed cancellations | 0 | 0 | **22** |
| Provider acceptance after barrier | 0 | 0 | 0 |

**95% fewer unresolved observations** in this finite scripted suite. Verification did not prevent more late commits than cancel-only; it revealed what happened. Two unavailable observers remained unknown. Neither baseline falsely claimed confirmation.

Additional evidence includes 15 actual local Ollama planning calls, a held-out model-policy rejection that admitted zero provider jobs, and nine live-model resilience trials against synthetic provider faults. See [results and limitations](RESULTS.md), [scripted data](benchmark-results.json), [local model data](live-ollama-results.json), and [resilience trials](resilience-live-results.json).

## Sentry integration

The published [Sentry challenge article](https://dev.to/harshita445/i-stopped-my-ai-agent-its-payment-still-went-through-49pm) provides cloud-trace screenshots and trace identifiers from the submission run. The local benchmark files are separate experiments, not cloud-ingestion evidence.

```powershell
python -m pip install -r requirements.txt
python launch.py --local-ollama --sentry --open
```

Configure your project DSN privately when prompted. Never commit credentials. Choose **Live model** to generate actual model and tool spans; scripted mode does not manufacture model/token spans. Inspect model requests, real token usage, tool execution, propagated HTTP traces, external commitment, cancellation, observer readback and compensation.

Telemetry collected before 24 December 2026 uses an earlier identifier namespace. The native Ollama tool call selects a constrained procurement ordering; the gateway validates the resulting plan and executes the scheduled operations. It is not an unrestricted autonomous agent.

## Reproduce the experiments

From the complete application directory:

```powershell
python -m unittest discover -s tests -v
python benchmark.py --scale .3 --output benchmark-results.json
python benchmark.py --local-ollama --repeat 5 --scale .3 --output live-ollama-results.json
python live_policy_evidence.py
python resilience_benchmark.py --live --repeat 3 --output resilience-live-results.json
```

| Source | Responsibility |
| :--- | :--- |
| [app.py](app.py), [engine.py](engine.py) | Gateway, stop barrier, policy, receipts and recovery |
| [provider.py](provider.py) | Independent provider ledger and worker |
| [telemetry.py](telemetry.py), [verify_sentry.py](verify_sentry.py) | Trace instrumentation and read-only ingestion verification |
| [ollama_local.py](ollama_local.py) | Native local-model adapter |
| [static/](aftercall-github-upload/static), [tests/](aftercall-github-upload/tests) | Dashboard, Three.js replay and test suite |

## Scope and limitations

- Local release candidate, not a production multi-tenant system or real payment processor.
- Single-process stop barrier; distributed deployments would need shared fencing. Stop may wait for an admitted HTTP call.
- Bounded observation; unavailable or irreversible effects may remain unsettled. Receipts have consistency checks, not authenticated signatures.
- Synthetic provider outcomes are not commercial outcomes, and scaled timings are not production latency measurements.

For the complete implementation notes, environment setup, evidence reproduction and limitations, see the [technical guide](aftercall-github-upload/README.md) and [release notes](RELEASE.md).

---

Submitted to the Sentry Agent Tracing Challenge on December 23, 2026. This is a human-directed project developed with AI assistance; the article includes its disclosure.

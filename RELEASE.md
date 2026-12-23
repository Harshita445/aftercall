# Aftercall: release candidate checklist

## Local release

Requirements: Python 3.10+, local Ollama installation with the supported model
already present for live mode, Node 22+ and Chromium/Edge for browser tests.
The scripted sandbox needs only Python's standard library.

From the extracted repository root:

```powershell
python launch.py --healthcheck
python -m unittest discover -s tests -v
node --check static/app.js
$env:PYTHONPATH = (Get-Location).Path
python tests/browser_smoke.py --profile observer_recovers
python tests/browser_smoke.py --live --profile observer_recovers
python launch.py --local-ollama --open
```

Use Ctrl+C to stop the launcher. For a scripted demo omit --local-ollama.
The launcher generates per-session writer, observer and oracle credentials.
Data persists under artifacts/private, excluded from all release archives.
Do not expose either service on a public interface or tunnel.

## Security and operational boundaries

- Loopback binding and Host/Origin/Sec-Fetch-Site checks mitigate cross-site
  actions and browser DNS rebinding; POST accepts JSON only.
- CSP restricts scripts/styles to same-origin and disallows embedding.
- Strict API schemas reject unknown parameters, wrong types and oversized
  strings; the transport limits JSON body sizes.
- A 12-active-run admission limit rejects excess new runs with HTTP 429.
- /api/health checks provider readiness without making external tool writes.
- Each run reconciles independently; a reconciliation exception for one run
  does not skip the remaining runs.
- Shutdown joins in-process worker and agent threads so SQLite handles are
  released before the engine is reused. In-flight model requests can take
  their configured timeout. Abrupt process termination remains possible;
  restart closes dispatch barriers instead of replaying queued actions.
- The new approval dialog is explicit and version checked server-side.
  Cancel does not initiate a write; stale approval is rejected.

This is safe for an isolated research demo, not a production-grade service.
Local processes can access the API; there is no multi-tenant authentication,
distributed lock, durable external queue or real payment integration.
The UI is responsive and keyboard-operable using native controls, but no
formal WCAG audit or external penetration test has been completed.
The included CI workflow has not been run remotely.

## Sentry gate

The official Sentry Agent Tracing Challenge requires actual model/tool/token
traces sent to Sentry, genuine screenshots, write-up, and demo video or URL.
As checked on 22 Dec 2026, the official entry period ends 27 Dec at 11:59 PM PST
(28 Dec, 1:29 PM IST). Recheck both pages before entering:

- https://dev.to/challenges/sentry-2026-12-02
- https://dev.to/page/sentry-2026-12-02-contest-rules

Install the SDK in the environment with internet access, configure an HTTPS
Sentry DSN privately, and run the live model:

```powershell
python -m pip install -r requirements.txt
python launch.py --local-ollama --sentry --open
```

Choose Live model and run the late payment and transient observer outage
profiles. Observe the barrier, ACK, late commit, recheck and compensation.
Record the real Sentry trace IDs and verify model/tool spans and token usage
in Sentry; use verify_sentry.py with a read-only API token where appropriate.
See README.md and SENTRY_SUBMISSION_DRAFT.md for the complete workflow.

Do not publish the draft before the genuine evidence and demo are captured.
No Sentry ingestion or public deployment is asserted by this local release.
## Verified release test run (22 December 2026)

- Python regression: 24/24 passed after fixing a shutdown race that
  intermittently left a Windows SQLite file handle open. The initial run
  exposed the failure; the final regression suite passed.
- Chromium scripted browser smoke: passed against the transient observer
  outage, recheck, cancellation of the approval dialog, confirmed
  compensation, and reopening the saved receipt.
- Chromium live Qwen2.5 0.5B browser smoke: passed against the same
  scenario; displayed 233 input tokens, 22 output tokens and 5,390 ms
  model latency for the selected verified run.
- Responsive browser layout checks: no page-level horizontal overflow
  at 320, 390, 768, 1024, and 1440 CSS pixels. The operation table
  intentionally scrolls internally on narrow screens.
- Screenshots inspected for desktop and mobile layout. The final
  mobile navigation includes visible short labels.
- No SDK configured, no DSN configured, no remote Sentry claims.

## V6 Sentry evidence workflow

Sentry SDK 2.78.0 installed successfully in the project-local .venv.
Run the actual SDK transport check without cloud credentials:

```powershell
.\.venv\Scripts\python.exe sdk_transport_check.py --output artifacts/private/sdk-test.json
```

This uses real HTTP envelopes and real local Ollama inference; it does NOT
send anything to Sentry cloud. The included two successful runs captured
67/66 and 74/73 spans/linked relationships, respectively, with 255 model
tokens each. The latter has timestamps and operation IDs. See
sdk-local-transport-evidence.json and sdk-local-transport-timing.json.

Run all cloud submission scenarios using your actual Sentry DSN:

```powershell
.\.venv\Scripts\python.exe submission_run.py
.\.venv\Scripts\python.exe verify_sentry.py --org YOUR_ORG --project YOUR_PROJECT --results artifacts/private/submission/results.json
```

The first prompts quietly for a DSN and executes three-policy comparison
trials, three transport-fault trials, and a compensation demonstration.
The verifier prompts quietly for an org-read token and checks actual
conversation and trace metadata. A flush isn't proof of ingestion.
Choose a fresh --output-dir for repeat runs.

Optional captioned live browser recording:

```powershell
.\.venv\Scripts\python.exe -m pip install imageio-ffmpeg
.\.venv\Scripts\python.exe record_demo.py
```

The demo recorder explicitly removes the Sentry DSN for local recording.
The MP4 is genuine product footage, not a Sentry screenshot or a remote
trace. It must be paired with actual Sentry evidence in the submission.

## V6 verification

- 25/25 local regression tests passed, including exact Sentry conversation
  matching and input/output token split checks. A prior test assumed
  unrelated cooperative-profile jobs could never commit late; the test now
  compares observed outcomes with the independent provider oracle and
  separately requires the cooperative payment to be cancelled.
- Two actual SDK envelope runs with genuine model calls passed correlation
  and exact-token checks, including the distributed provider and compensation.
- 43-second H.264 demo recorded from live browser screenshots, verified by
  decoding the complete MP4 and inspecting the caption layout.
- Cloud-run command compiled and validates the SDK/DSN; it has NOT run against
  a Sentry project because an authenticated account is still pending.
- The final article is fact-checked against recorded local evidence.
  Cloud evidence, hosted demo/code link and public submission remain gated.

## V7 cloud evidence addendum

The earlier local-only gate is superseded for cloud ingestion: all ten real-model conversations observed in the authenticated Sentry project on 22 Dec 2026; two inspected waterfalls. The published DEV entry contains screenshots and trace IDs; internal dashboard metadata is not included in this public snapshot. No public production deployment or multi-tenant security is asserted.

## Aftercall release (22 December 2026)

- Renamed the product Aftercall; tagline: Verify what your agents actually changed.
- Replaced the entire frontend style layer; locally hosted IBM Plex fonts, Lucide icons and Motion (licenses included). New filterable event stream, evidence finding, and policy comparison matrix.
- 25/25 regression tests passed; scripted browser smoke verified recovery, recheck, history and overflow at 320, 390, 768, 1024 and 1440 pixels.
- Fresh 45-second live-model MP4: 233 input, 22 output tokens; 6,969 ms model latency. Local demo is separate from historical cloud traces.
- Drive hosted demo updated, matching MD5 and public-link reader verified.
- This is a local research sandbox, not production banking or multi-tenant software.

## Incident studio update (23 December 2026)

- Three.js locally bundled, orbitable effect topology, operation inspection and read-only recorded timestamp replay. The receipt always shows latest verified state.
- 25/25 regression tests passed; browser smoke exercised replay, recheck, recovery, and desktop/mobile overflow.
- Fresh 48.5-second local live Qwen demo captured 97 browser screenshots: 233 input tokens, 22 output tokens, 3,422 ms model latency. Verified full MP4 decoding, replay frame inspection and Drive MD5 match; link-reader permission retained.
- Historical Sentry cloud evidence is separate from this local replay.

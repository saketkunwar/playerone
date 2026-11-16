# Review of task 32 (Doctor and metrics, A22)

Verdict: APPROVED.

Evidence
- `GET /api/doctor` is mounted in `src/capme/app.py` through `build_doctor_router`. It sits behind the bearer middleware. The Playwright test confirms a 401 without a token.
- `GET /api/projects/{id}/metrics` is in `agent/rest.py`, which `app.py` already mounts.
- The Doctor has all 11 checks of Req 22.4, each with a 10 s timeout and a fix hint. Details are passed through `redact`. The checks make no generation call. The Model API check lists models only. The ACP check stops after `initialize`.
- `TurnRecorder` stores first_event, first_text, duration, credits, tokens and permission waits when a turn closes. `PresenterRunner` stores the Presenter latency. Percentiles use the nearest-rank method over the last 100 turns, per backend.
- The UI is reachable. The nav bar has a Doctor button in `AppShell`, and each Project row on the home page has a Metrics button. The Doctor and Metrics pages render with the shared Loaded wrapper.
- I re-ran `test_turn_metrics_doctor_a22_unit.py` and got 8 passed. I re-ran `test_wave5_doctor_metrics_playwright.py` and got 1 passed. That test drives the real page against the real backend, with a fake ACP agent and a real approval. I re-ran the vitest file `metrics_doctor_pages.unit.test.ts` and got 5 passed. Free memory was above 4 GiB. Each job ran under a 4G cap. I ran no tev1 tests.
- Screenshots `32_doctor_page.png`, `32_metrics_page.png` and `32_metrics_empty.png` were saved to `.agents/tasks/wave5/screens/`. In the Doctor screenshot no secret value is shown.

Non-blocking observation
- Presenter latency is written by an UPDATE that races with the turn_metrics INSERT OR REPLACE. A Presenter that finishes before the INSERT would leave presenter_ms NULL. A real LLM call makes this unlikely.

# Backend section 1: Builder record

Written by the orchestrator from the capme-builder final messages (sessions sess_efd3ef41..., sess_e81f565a...). The Builder's profile cannot write .agents/, so the record could not be written by the Builder itself.

## Changed (src/capme)
- agent/projects.py: diff_ignore on Project/Create/Patch/_CONFIG_KEYS (entries 1-200 chars)
- bridge/server.py: register(..., event_type), disconnect_hooks
- agent/wire.py (new): AgentWire for agent.control, agent.prompt, agent.subscribe, desk.open.request, agent.session with capabilities, agent.facts, withdrawn fan-out; `_persist_turn_state` stores approval decisions with the work diff
- agent/session_state.py (new): L3SessionStore, store_event, stored sessions, facts recompute (`_turn_decisions` feeds replay), view state
- agent/rest.py (new): GET /api/projects/{id}/sources, /api/projects/{id}/budgets, /api/agent/sessions/{sid}/views/{template_id}, /api/agent/capabilities; 503 AGENT_DISABLED without stack. No ungated route: ledger.resolve already releases the hold
- agent/presenter_run.py (new): PresenterRunner
- agent/stack.py, agent/gateway.py (set_mode, event persistence before delivery, turn_stored call), agent/orchestrator.py (turn_hook, stored_hook), agent/budget.py (usage_today, limit_for), deskhitl.py (answer_hooks)
- app.py: mounts the router; reads [agent].kiro_bin/presenter and [budgets] via frontend= or config/capme.toml
- Untouched: views/, presenter.py, facts.py, voice.py

## Tests (tests/unit/python)
- New: agent_wire_env.py (helper), test_agent_wire_handlers_unit.py (12), test_agent_rest_unit.py (6), test_presenter_run_unit.py (3), test_agent_wire_app_fake_acp_unit.py (1: real app, desktop + phone, fake ACP agent via kiro_bin), plus the live-vs-replay test `test_replayed_facts_keep_the_approval_decisions_of_the_live_facts`
- Edited: test_projects_store_rest_unit.py

## Ran (as reported by the Builder)
- Projects tests: 10 passed. New files: 22 passed. 18 related existing files: 201 passed.
- Full `pytest tests -m "not tev1" --ignore=tests/unit/python/test_desk_approval_playwright.py` (4G cap): exit 0. First pass 1914 passed, 2 skipped, 32 deselected; after the fix 1915 passed.
- `mypy --strict src/capme src/capme_verification`: no issues in 160 files.
- NOT RUN: tev1 tests, Playwright, locked gates 24.2/25.x/28.2 (left to the gates-a and gate-253 steps).

## Open points (Builder choices)
- Notice codes: PROJECT_NOT_FOUND, PROJECT_ARCHIVED, AGENT_START_FAILED, INVALID_PAYLOAD, AGENT_CONTROL_FAILED, MODES_UNSUPPORTED, MODE_UNKNOWN, plus the GatewayNotice codes.
- Nothing previously wrote agent_sessions/agent_events, so L3SessionStore and event persistence were added (backend column mapped to KIRO_ACP/DIRECT).
- agent.facts payload: rows, files_changed, ungated, stop_reason, presenter_status (PENDING, then RELEASED/FAILED/SKIPPED/BUDGET_BLOCKED), presenter_message_id. Sent at turn end and again after the Presenter. Facts source facts/<sid>/<turn> is registered after the record is stored.
- Replayed facts keep approval decisions (stored in work_diffs.entries_json, no migration). check_runs are not stored, so replayed facts lack them.
- Presenter: background task; a SYSTEM_ERROR CSP is not sent; SKIPPED when there is no provider or client; on_demand not wired; Presenter token use not recorded in the budget; prompt = facts segment + last 40 message lines.
- Budget defaults (50 credits, 2M tokens/day) now apply.
- Not wired: resuming old sessions after a restart (agent.prompt returns SESSION_NOT_FOUND); max_agent_processes and idle timeout from config.
- Desktop must rename ignore_lists to diff_ignore.
- The Playwright test must set HOME to a temp dir (write_profile writes ~/.kiro/agents when agents_dir is None).

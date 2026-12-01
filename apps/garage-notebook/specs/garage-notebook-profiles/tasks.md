# Garage Lab Notebook: Profiles, Engine Reasoning and Audit UI - Tasks

Status 2026-11-27: 458 tests pass, mypy --strict clean, all three demos pass.

- [x] 1 Profile model, loader, electronics profile as data, `profile list|validate`
- [x] 2 Profile-driven parser (golden fixtures guard the electronics behavior)
- [x] 3 Profile-driven CSP builder, checkers, tracer. Fit rules compare with the previous run
- [x] 4 Engine-native reasoning: Allen, Belnap, earcon rule, glance, view documents, comparative matrix. Gaps in `docs/schema-gap.md`
- [x] 5 Storage and API: profile per request, numbering per profile, migration (backup first), rejections, `GET /profiles`
- [x] 6 Woodworking and generic profiles, per-profile demos that check themselves
- [x] 7 New domains: `profile new|test`, token-gated `PUT /profiles/{id}` and `POST /profiles/test`, atomic save, versions
- [x] 8 Hash-chained event log, `ledger verify`, advisor seam. Jev stubs removed
- [x] 9 Audit web UI: login, dashboard, runs, run detail, refused
- [x] 10 Audit web UI: compare, cause, event log, profile editor with test panel
- [x] 11 Android: Back button, project-type picker, view rendering. APK 0.2.0 builds
- [ ] 11b Install and walk through on the phone: NOT YET MEASURED (phone not connected)
- [x] 12 Docs, specs, final checks
- [ ] Claim confidence from the engine's `derive`: needs a span-entailment classifier (deferred with JEV)
- [ ] A Jev advisor on Ollama (`OLLAMA_HOST`): deferred by the owner

---
inclusion: fileMatch
fileMatchPattern: "tests/**"
---

# Testing conventions

Source: requirements.md Req 24.30, 24.42, 24.43.

- Property tests use Hypothesis for Python code, fast-check for TypeScript (Desktop_Client), and Kotest property testing for Kotlin (Android_App) (Req 24.30).
- Tests that exercise Jev_Classifier behaviour call `tev1` through local Ollama. Do not replace `tev1` with a mock or recorded responses (Req 24.42).
- Warm `tev1` once per test session before the first classifier test, so cold-load time is excluded from latency measurements (Req 24.42).
- A test for deterministic code that consumes classifier results (for example the Mutation_Risk_Gate, Belnap_Verifier, or Voice_Intent_Resolver dispatch logic) may supply generated classifier results through the Jev_Classifier interface, so the property holds for every possible classifier output (Req 24.43).
- Only the Verifier_Compiler writes under `tests/properties/`. The Builder writes `tests/unit/` (see info-barrier.md).
- The Vanilla_Baseline_Agent follows the same classifier rules (Req 26.19).

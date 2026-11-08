---
inclusion: fileMatch
fileMatchPattern: ["src/desktop/**/*.ts", "src/desktop/**/*.tsx"]
---

# Desktop_Client conventions

Source: design.md (Technology Stack, Repository layout, Pre_Fix_Snapshot detection). Only rules stated there are listed.

- TypeScript 5, React 18, Vite. Built to static assets served by FastAPI.
- Tests run with vitest and property tests use fast-check. Vitest reads from `tests/unit/desktop` and `tests/properties/desktop`, not from `src/desktop`.
- The code must pass `tsc --noEmit -p src/desktop`.
- TypeScript types for the CSP and wire formats are generated from the JSON Schema that `capme.csp.models.export_schemas()` writes. Do not hand-edit generated types.
- TODO(verify): eslint is listed in tasks.md task 1.2, not in design.md. No eslint rules are stated, so none are given here.

# Optional `fact_assertion` on client CSP models (task 24.4)

The TypeScript `CspView` and Kotlin `AuditClaim` now accept the optional CSP 1.1.0 `fact_assertion` ({kind, subject}) on audit claims. 1.0.0 payloads without the field still parse. The change is additive and sits only in the two model files plus two new unit tests.

Watch for: nothing blocking. The suite results were not available to this review (not re-run, per instructions), so "existing tests and fixtures still pass" is not confirmed here (possible gap, not a defect).

**Verdict**: APPROVED

## High-level view

Both clients model the new field as optional and nullable, so old payloads and render fixtures are unaffected. TypeScript types `kind` as a closed `FactKind` union (9 values), while Kotlin keeps it as a plain `String`; the compiler does not use the field, so this is harmless today.

<details>
<summary>Issues (2)</summary>

1. **Kind typing asymmetry (possible, minor)** — TS restricts `kind` to a union, Kotlin accepts any string; a future server-side FactKind addition would be a compile-time TS mismatch only. Optionally note it in the 1.1.0 docs.
2. **Test depth (confirmed, minor)** — the TS test only asserts `compile()` does not throw; it does not check the parsed type shape (compile-time only). Acceptable for an additive model change.

</details>

<details>
<summary>Details</summary>

## Kotlin model and Moshi parsing

`AuditClaim` gains `factAssertion: FactAssertion? = null` with `@Json(name = "fact_assertion")`. The default keeps 1.0.0 JSON parsing, and no source caller constructs `AuditClaim(` positionally (grep of src and tests found only build artefacts). `CspFactAssertionTest` covers both the present and absent cases through the Moshi Kotlin adapter.

## TypeScript model

`audit_claims` changes from an inline type to `AuditClaimView` with `fact_assertion?: FactAssertion | null`. The vitest test feeds claims with a value, with the field absent and with null into `compile`, which covers Req 8.4's tolerance requirement.

</details>

<details>
<summary>File map</summary>

- src/android/app/src/main/kotlin/com/example/capme/compiler/Csp.kt — FactAssertion and optional field
- src/desktop/src/compiler/csp.ts — FactKind, FactAssertion, AuditClaimView
- tests/unit/android/capme/compiler/CspFactAssertionTest.kt — new
- tests/unit/desktop/csp_fact_assertion.unit.test.ts — new

Full diff: `git diff -- src/desktop/src/compiler/csp.ts src/android/app/src/main/kotlin/com/example/capme/compiler/Csp.kt`

</details>

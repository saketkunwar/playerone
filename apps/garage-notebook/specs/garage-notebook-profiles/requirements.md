# Garage Lab Notebook: Profiles, Engine Reasoning and Audit UI - Requirements

## Purpose

Make the notebook work for any kind of project, show the CAPME engine doing the reasoning, and let the owner audit everything later.

## Requirements

1. **Domains are data.** What a project is made of, and how it is spoken, lives in a profile file, not in code. Electronics keeps its current behavior exactly. Woodworking and a generic fallback ship with it.
2. **New domains without code.** The owner can create, test and save a profile from the command line, an API or a browser. A bad profile is refused with every problem listed. Saving never changes stored runs.
3. **The engine reasons.** Contradictions between runs are found by the engine's Allen interval check, values are joined with Belnap logic, and the earcon comes from the engine's rule. Each span cites the exact words it rests on, checked by the engine's validator.
4. **Honesty about gaps.** Where the engine needs something the notebook does not have (a span-entailment classifier), that is documented and the value is left unset, not imitated.
5. **Audit.** An admin web UI shows every run, span, engine verdict, refused narration, comparison and event. It needs a token. Narrations are untrusted text and are never shown as markup.
6. **Tamper evidence.** Everything stored is recorded in a hash chain, and a stored run can be checked against its event.
7. **Navigation.** The timeline screen has a visible Back button and the phone can choose the kind of project.
8. **A classifier later.** A classifier may add flags but can never clear a conflict or remove a claim. It is not built now.

## Non-functional

- No new dependencies beyond the engine's.
- No secrets in files, logs or pages. The admin token is an environment variable.
- The existing phone app keeps working unchanged against the new server.
- Deterministic code decides truth.

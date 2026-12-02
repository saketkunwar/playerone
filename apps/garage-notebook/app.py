#!/usr/bin/env python3
"""Garage Lab Notebook command line. Uses the same service functions as the HTTP API.

The command line keeps nothing on disk. Use `serve` to run the HTTP API, which stores runs.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from notebook import service
from notebook.llm.fallback import Proposer
from notebook.profiles import DEFAULT_PROFILE_ID, Profile, UnknownProfile, registry
from notebook.state import RunState, state_from_spans
from notebook.service import DEFAULT_USER_ID, BuiltEntry, NarrationError

USAGE = """Commands:
  process <text>         Process one narration (add --profile <id> to pick a domain)
  batch <file>           Process the narration lines in a file (other lines are skipped)
  causal <file>          Ask which change caused the improvement, from a file of narrations
  api <text>             Print the JSON the API returns for one narration
  export <file> [out]    Write the JSON for every narration line in a file
  demo [id]              Run the seeded demo and check it (--profile <id>, or a demo id such as joinery-mallet)
  demo <id> --record     Record a joinery demo into notebook/demos/recorded/<id>.sqlite3 (use with --llm; NOTEBOOK_LLM_REPLAY=1 for saved answers only)
  record-session <id>    Record a session script (notebook/demos/<id>.session.json) through the API, with the model's answers
                         saved in notebook/demos/recorded/llm-cache/<id> (use --llm to ask the model; NOTEBOOK_LLM_REPLAY=1 replays)
  --llm                  With process, batch, demo: ask the model about text the rules did not understand
                         (needs a Muse key; NOTEBOOK_LLM=on does the same; NOTEBOOK_LLM_REPLAY=1 uses only saved answers)
  export-site [--build] [dir]
                         Write the recorded demos as a static site (default ../../showcase/dist/garage). No model, no network.
                         --build also makes the CAPME demo (needs node and npm)
  ledger verify [db]     Check the event log of a database (default: the notebook's own)
  eval [--llm] [--set dev|heldout|demos] [--profile <id>]
                         Score the parser against the hand-written answer key (default profile joinery). --llm adds the model
                         and the gates; every model run on the held-out set is logged in notebook/eval/heldout_runs.jsonl
  serve [host] [port]    Run the HTTP API (default 127.0.0.1:8000, no login)
  profile list           List domain profiles (built-in and yours)
  profile validate <f>   Check a profile file and print every problem
  profile new <id>       Write a starter profile for a new domain into data/profiles/
  profile test <id|file> <text> [--earlier <text> ...]
                         Show what a profile makes of a sentence, without saving anything
  profile draft <base> <new id> <description>
                         Ask the model to draft new variables (needs --llm). Prints the draft; saves nothing
  interactive            Enter interactive mode"""


def print_header(title: str) -> None:
    print("\n" + "=" * 60)
    print(f"  {title}")
    print("=" * 60)


ACTIVE_PROFILE: Profile = registry.get(DEFAULT_PROFILE_ID)
PROPOSER: Proposer | None = None  # set when --llm is given or NOTEBOOK_LLM=on; otherwise the rules alone read each run


def build(text: str, next_run: int, previous: RunState | None = None) -> BuiltEntry | None:
    """Build one validated entry, printing the reason when it is rejected."""
    try:
        return service.build_entry(text, next_run, ACTIVE_PROFILE, previous, None, PROPOSER)
    except NarrationError as exc:
        print(f"Rejected ({exc.code}): {exc.message}")
        return None


def print_entry(entry: BuiltEntry) -> None:
    csp = entry.csp
    print(f"Run: {entry.run_number}")
    print(f"Earcon: {csp.epistemic_summary.earcon_cue.name if csp.epistemic_summary.earcon_cue else None}")
    print(f"Headline: {csp.spoken_projection.bluf_headline}")
    if service.needs_clarification(csp):
        print(f"Question: {service.CLARIFYING_QUESTION}")
    for claim in csp.audit_claims:
        print(f"  - {claim.derivation.name}: {claim.statement}")
    for span in csp.provenance_ledger:
        print(f"  span {span.span_id}: {span.claim_predicate} = {span.value}")


def build_all(lines: list[str]) -> list[BuiltEntry]:
    """Build the lines in order. Each run is checked against the values stated in the runs before it."""
    entries: list[BuiltEntry] = []
    for line in lines:
        entry = build(line, len(entries) + 1, _state_of(entries))
        if entry is not None:
            entries.append(entry)
    return entries


def _state_of(entries: list[BuiltEntry]) -> RunState:
    """What the runs built so far established, for checking the next one against."""
    spans = [s for e in entries for s in e.csp.provenance_ledger]
    return state_from_spans(spans, ACTIVE_PROFILE, {e.run_number: e.text for e in entries})


def read_narrations(path: Path) -> list[str] | None:
    if not path.is_file():
        print(f"Error: file not found: {path}")
        return None
    content = path.read_text(encoding="utf-8")
    lines = service.narration_lines(content)
    total = len([ln for ln in content.splitlines() if ln.strip() and not ln.startswith("#")])
    print(f"{len(lines)} narration lines found, {total - len(lines)} other lines skipped.")
    return lines


def print_causal(entries: list[BuiltEntry], metric: str | None = None) -> None:
    spans = [s for e in entries for s in e.csp.provenance_ledger]
    result = service.causal_response_from_spans(DEFAULT_USER_ID, spans, metric, ACTIVE_PROFILE)
    metric = result["metric"]
    print_header("Causal Tracer")
    print(f"Answer: {result['answer']}")
    for trace in result["traces"]:
        print(f"  - Run {trace['run_numbers'][1]}: {metric} up {trace['delta']:.2f}, spans {trace['span_ids']}")


def run_batch(path: Path) -> None:
    lines = read_narrations(path)
    if lines is None:
        return
    print_header(f"Batch: {path.name} (profile {ACTIVE_PROFILE.id})")
    entries: list[BuiltEntry] = []
    for line in lines:
        print(f"\nText: {line}")
        entry = build(line, len(entries) + 1, _state_of(entries))
        if entry is not None:
            entries.append(entry)
            print_entry(entry)


def _print_dry_run(result: dict[str, object]) -> None:
    print(f"Profile: {result['profile']}")
    print(f"Cleaned text: {result['cleaned']}")
    for note in result.get("notes", []):  # type: ignore[attr-defined]
        print(f"Note: {note}")
    matches = result.get("matches", [])
    print(f"Rules that matched ({len(matches)}):")  # type: ignore[arg-type]
    for match in matches:  # type: ignore[attr-defined]
        print(f"  - {match['kind']} rule {match['rule']!r} matched {match['matched']!r}")
    if not result["accepted"]:
        error = result["error"]
        print(f"NOT UNDERSTOOD ({error['code']}): {error['message']}")  # type: ignore[index]
        return
    print(f"Earcon: {result['earcon']}   Conflict: {result['has_conflict']}")
    print(f"Spoken: {result['headline']}")
    if result.get("clarifying_question"):
        print(f"Question: {result['clarifying_question']}")
    for span in result["spans"]:  # type: ignore[attr-defined]
        print(f"  span {span['id']} [{span['kind']}] {span['entity']} / {span['predicate']} = {span['value']}"
              f"   cites: {span['text']!r}")
    for claim in result["claims"]:  # type: ignore[attr-defined]
        print(f"  claim {claim['derivation']}: {claim['statement']}")
    for pair in result["allen"]:  # type: ignore[attr-defined]
        print(f"  Allen {pair['a']} / {pair['b']}: {pair['relation']} -> {pair['class']}")
    print(f"  Belnap dominant: {result['dominant']}")


def run_profile(args: list[str]) -> int:
    from notebook import dryrun
    from notebook.profiles import ProfileError, load_profile_file, parse_profile, registry
    from notebook.profiles.scaffold import new_profile

    if args[:1] == ["list"]:
        for info in registry.list():
            kind = "built-in" if info.built_in else "yours"
            print(f"{info.id:<14} v{info.version:<3} {kind:<9} {info.name}  [{info.content_hash[:12]}]")
        for name, problem in registry.problems().items():
            print(f"{name:<14} NOT LOADED: {problem}")
        return 0
    if args[:1] == ["validate"] and len(args) == 2:
        path = Path(args[1])
        if not path.is_file():
            print(f"No such file: {path}")
            return 1
        try:
            profile = load_profile_file(path)
        except ProfileError as exc:
            print(exc)
            return 1
        print(f"OK: {profile.id} v{profile.version}, {len(profile.variables)} variables, "
              f"{len(profile.change_rules)} change rules, {len(profile.fit_rules)} fit rules")
        return 0
    if args[:1] == ["new"] and len(args) in (2, 3):
        try:
            data = new_profile(args[1], args[2] if len(args) == 3 else None)
            profile = parse_profile(data, source="the starter profile")
            if registry.is_built_in(profile.id) or any(i.id == profile.id for i in registry.list()):
                print(f"A profile named {profile.id!r} already exists. Pick another id, or edit its file.")
                return 1
            registry.save(profile)
        except (ValueError, ProfileError) as exc:
            print(exc)
            return 1
        print(f"Wrote {registry.path_for(profile.id)}")
        print(f"Edit it, then try: python app.py profile test {profile.id} \"set the setting to 5, result is 7\"")
        return 0
    if args[:1] == ["test"] and len(args) >= 3:
        target, text = args[1], args[2]
        earlier = args[args.index("--earlier") + 1 :] if "--earlier" in args else []
        try:
            if Path(target).is_file():
                profile = load_profile_file(Path(target))
            else:
                profile = registry.get(target)
        except ProfileError as exc:
            print(exc)
            return 1
        except UnknownProfile:
            print(f"No profile or file {target!r}. Try: profile list")
            return 1
        _print_dry_run(dryrun.dry_run(profile, text, earlier))
        return 0
    if args[:1] == ["draft"] and len(args) == 4:
        from notebook.llm import draft as drafting
        from notebook.llm.client import LLMUnavailable

        if PROPOSER is None:
            print("The model is off. Add --llm (and a Muse key), or set NOTEBOOK_LLM=on.")
            return 1
        try:
            result = drafting.draft_profile(registry.get(args[1]), args[2], args[3], PROPOSER.ask)
        except (UnknownProfile, drafting.DraftError, ProfileError, LLMUnavailable) as exc:
            print(f"No draft: {exc}")
            return 1
        print(f"Draft of {result.new_id}, based on {result.base_id}. NOTHING WAS SAVED.")
        for variable in result.diff["variables"]:
            words = f"  allowed: {', '.join(variable['allowed'])}" if variable.get("allowed") else ""
            print(f"  new variable {variable['id']} ({variable['kind']}): {variable['label']}{words}")
        for rule in [*result.diff["change_rules"], *result.diff["measurement_rules"]]:
            print(f"  rule {rule['id']}: {rule['pattern']}")
        print(f"Diff sha256 {result.diff_sha256}\nProfile sha256 {result.profile_sha256}")
        print("To approve it, make the draft in the audit UI (/admin/drafts) and approve it there.")
        return 0
    print("Usage: profile list | validate <file> | new <id> | test <id|file> <text> [--earlier <text> ...] | draft <base> <new id> <description>")
    return 1


def run_ledger(args: list[str]) -> int:
    import os

    from notebook import eventlog
    from notebook.server import DB_PATH_ENV, DEFAULT_DB_PATH

    if args[:1] != ["verify"] or len(args) > 2:
        print("Usage: ledger verify [database file]")
        return 1
    path = Path(args[1]) if len(args) == 2 else Path(os.environ.get(DB_PATH_ENV, str(DEFAULT_DB_PATH)))
    report = eventlog.verify_database(path)
    print(f"Database: {path}")
    print(f"Events: {report.events}   Runs checked: {report.runs_checked}   Backfilled: {report.backfilled}")
    print(f"Head hash: {report.head_hash}")
    if report.ok:
        print("OK: the chain is intact and every stored run matches its event.")
        return 0
    print("PROBLEMS FOUND:")
    for problem in report.problems:
        print(f"  - {problem.message}")
    return 1


def run_eval(args: list[str]) -> int:
    from notebook.eval import run as evaluation

    profile_id = "joinery"
    sets: tuple[str, ...] = ("dev", "heldout", "demos")
    proposer = None
    if "--llm" in args:
        args = [a for a in args if a != "--llm"]
        proposer = Proposer.from_env(force=True)
    if "--profile" in args:
        position = args.index("--profile")
        if position + 1 >= len(args):
            print("--profile needs a profile id.")
            return 1
        profile_id = args[position + 1]
    if "--set" in args:
        position = args.index("--set")
        if position + 1 >= len(args) or args[position + 1] not in ("dev", "heldout", "demos"):
            print("--set needs one of: dev, heldout, demos")
            return 1
        sets = (args[position + 1],)
    try:
        text, ok = evaluation.report(profile_id, sets, proposer)
    except evaluation.EvalError as exc:
        print(f"Cannot evaluate: {exc}")
        return 1
    print(text)
    return 0 if ok else 1


def run_export(args: list[str]) -> int:
    import shutil
    import subprocess

    from notebook import export_capme, export_site
    from notebook.record import RECORDED_DIR

    build = "--build" in args
    args = [a for a in args if a != "--build"]
    out = Path(args[0]) if args else export_site.DEFAULT_OUT
    try:
        if build:
            npm = shutil.which("npm")
            if npm is None:
                print("Cannot build the CAPME demo: npm is not installed.")
                return 1
            export_capme.write_fixture(RECORDED_DIR)
            project = export_site.SITE_DIR / "capme"
            if not (project / "node_modules").is_dir():
                subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=project, check=True)
            subprocess.run([npm, "run", "build"], cwd=project, check=True)
        result = export_site.export_site(out)
    except (export_site.ExportError, subprocess.CalledProcessError) as exc:
        print(f"Cannot export: {exc}")
        return 1
    for d in result.demos:
        print(f"{d.slug:<8} {d.runs} runs, {d.pages} pages, {d.audio_files} audio clips, event log head {d.head_hash[:16]}…")
    print("capme    " + ("the CAPME audit page over the recorded mallet session" if result.capme else "not built (run: app.py export-site --build)"))
    print(f"Wrote {result.pages} pages to {result.out_dir}")
    return 0


def run_demo(args: list[str]) -> int:
    from notebook import demo

    record = "--record" in args
    args = [a for a in args if a != "--record"]
    demo_id = args[0] if args else ACTIVE_PROFILE.id
    if demo_id != ACTIVE_PROFILE.id and not demo.key_path(demo_id).is_file():
        print(f"No demo {demo_id!r}. Demos: a profile id, or joinery-mallet, joinery-gada.")
        return 1
    if record:
        from notebook import record as recording

        try:
            result = asyncio.run(recording.record_demo(demo_id, PROPOSER))
        except recording.RecordingError as exc:
            print(f"Cannot record: {exc}")
            return 1
        print(f"Recorded {result.demo_id}: {result.runs} runs, {result.events} events, model asked {result.asked}x "
              f"({result.accepted} accepted, {result.refused} refused){', profile draft approved' if result.drafted else ''}")
        print(f"  database   {result.db_path}\n  audio list {result.audio_manifest}\n  event log head {result.head_hash}")
        print("  The event log verifies. Recording again from the saved answers gives the same head hash.")
        return 0
    return asyncio.run(demo.main(demo_id, PROPOSER))


def run_record_session(args: list[str]) -> int:
    from notebook import record as recording

    if not args:
        print("Usage: app.py record-session <id> [--llm]")
        return 1
    session_id = next((a for a in args if not a.startswith("--")), "")
    cache = recording.RECORDED_DIR / "llm-cache" / session_id
    os.environ.setdefault("NOTEBOOK_LLM_CACHE_DIR", str(cache))
    proposer = Proposer.from_env(force="--llm" in args or os.environ.get("NOTEBOOK_LLM_REPLAY") == "1")
    if proposer is None:
        print("The model is off. Use --llm to ask it, or NOTEBOOK_LLM_REPLAY=1 to use the saved answers.")
        return 1
    try:
        result = recording.record_session(session_id, proposer)
    except recording.RecordingError as exc:
        print(f"Cannot record: {exc}")
        return 1
    print(f"Recorded {result.session_id}: {result.steps} sentences, {result.runs} runs, {result.answers} answers, {result.events} events")
    print(f"  database {result.db_path}\n  replies  {result.replies_path}\n  event log head {result.head_hash}")
    return 0


def run_serve(host: str, port: int) -> None:
    import uvicorn

    if host not in ("127.0.0.1", "localhost"):
        print("Warning: the API has no login. Use only on a trusted network, never the public internet.")
    uvicorn.run("notebook.server:app", host=host, port=port)


def interactive_mode() -> None:
    print_header("Garage Lab Notebook - Interactive Mode")
    print(USAGE)
    entries: list[BuiltEntry] = []
    while True:
        try:
            raw = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            return
        if not raw:
            continue
        command, _, arg = raw.partition(" ")
        command = command.lower()
        if command in ("quit", "exit"):
            return
        if command == "help":
            print(USAGE)
        elif command in ("narration", "process"):
            if not arg:
                print("Usage: process <text>")
                continue
            entry = build(arg, max((e.run_number for e in entries), default=0) + 1)
            if entry is None:
                continue
            entries.append(entry)
            print_entry(entry)
        elif command == "causal":
            print_causal(entries)
        else:
            print(f"Unknown command: {command}. Type 'help'.")


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] == "interactive":
        interactive_mode()
        return 0
    command, args = argv[1].lower(), argv[2:]
    if command == "eval":
        return run_eval(args)
    if command == "export-site":
        return run_export(args)
    if command == "record-session":
        return run_record_session(args)
    global ACTIVE_PROFILE, PROPOSER
    if "--llm" in args:
        args.remove("--llm")
        PROPOSER = Proposer.from_env(force=True)
    else:
        PROPOSER = Proposer.from_env()
    if "--profile" in args:
        position = args.index("--profile")
        if position + 1 >= len(args):
            print("--profile needs a profile id. Try: profile list")
            return 1
        try:
            ACTIVE_PROFILE = registry.get(args[position + 1])
        except UnknownProfile:
            print(f"No profile {args[position + 1]!r}. Try: profile list")
            return 1
        del args[position : position + 2]
    if command == "demo":
        return run_demo(args)
    elif command == "process" and args:
        entry = build(args[0], 1)
        if entry is None:
            return 1
        print_entry(entry)
    elif command == "batch" and args:
        run_batch(Path(args[0]))
    elif command == "causal" and args:
        lines = read_narrations(Path(args[0]))
        if lines is None:
            return 1
        print_causal(build_all(lines))
    elif command == "api" and args:
        entry = build(args[0], 1)
        if entry is None:
            return 1
        print(json.dumps(service.entry_response(DEFAULT_USER_ID, entry.run_number, "cli", entry.csp, profile_id=ACTIVE_PROFILE.id), indent=2))
    elif command == "export" and args:
        lines = read_narrations(Path(args[0]))
        if lines is None:
            return 1
        out = Path(args[1]) if len(args) > 1 else Path("output.json")
        entries = build_all(lines)
        out.write_text(
            json.dumps(
                [service.entry_response(DEFAULT_USER_ID, e.run_number, "cli", e.csp, profile_id=ACTIVE_PROFILE.id) for e in entries],
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"Exported {len(entries)} entries to {out}")
    elif command == "profile":
        return run_profile(args)
    elif command == "ledger":
        return run_ledger(args)
    elif command == "serve":
        run_serve(args[0] if args else "127.0.0.1", int(args[1]) if len(args) > 1 else 8000)
    else:
        print(USAGE)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

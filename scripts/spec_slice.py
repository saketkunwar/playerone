#!/usr/bin/env python3
"""spec_slice: print only the spec text one task needs.

The three spec files are about 415 KB (design.md 256 KB, requirements.md 115 KB, tasks.md 44 KB).
Reading them (or searching and re-reading them in many small steps) is the main cost of a task.
This script prints, in one call, about 5 to 30 KB:

  1. the task block from tasks.md (and its parent's header),
  2. only the requirement sections the task cites, with only the cited acceptance criteria,
  3. the design component section(s) the task names, e.g. "(component 11)",
  4. the correctness properties the task or its siblings name, e.g. "Properties 15, 16, 17".

It reads the spec files only. It writes nothing unless --out is given. It makes no network or LLM calls.
Python 3 standard library only, so it runs the same from the IDE terminal and from kiro-cli.

Examples (run from the repository root):
  python3 scripts/spec_slice.py 12.2
  python3 scripts/spec_slice.py 12.1 --out .kiro/spec-slices/12.1.md
  python3 scripts/spec_slice.py 5.2 --spec capme-agent-frontend --out .kiro/spec-slices/capme-agent-frontend/5.2.md
  python3 scripts/spec_slice.py --req 24.37 --req 26.2
  python3 scripts/spec_slice.py --design 11 --property 15
  python3 scripts/spec_slice.py 12.2 --amendment      # also print Design Amendment A

Exit codes: 0 ok, 2 bad input or spec text not found.
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SPEC_NAME = "capme-engine"
DEFAULT_SPEC = ROOT / ".kiro" / "specs" / DEFAULT_SPEC_NAME

TASK_RE = re.compile(r"^(\s*)- \[.\]\*? (\d+(?:\.\d+)*)\.? (.*)$")
REQ_HEAD_RE = re.compile(r"^### Requirement (\d+):")
CRIT_RE = re.compile(r"^(\d+)\.\s")
COMPONENT_RE = re.compile(r"\(components? ([A\d, and]+)\)")
PROPERTY_RE = re.compile(r"Propert(?:y|ies)\s+([A\d, and]+)")
NUM_RE = re.compile(r"\d+")
ID_RE = re.compile(r"A?\d+")   # engine ids are numbers (11); this spec's are prefixed (A26)


class NotFound(Exception):
    pass


def read_lines(path):
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise NotFound(f"cannot read {path}: {exc.strerror}")


def numbers(text):
    return [int(n) for n in NUM_RE.findall(text)]


def ids(text):
    """Component or property ids in a list such as '11, 12 and 13' or 'A25, A6'."""
    return ID_RE.findall(text)


def id_key(ident):
    return (ident.startswith("A"), int(ident.lstrip("A")))


# ---------- tasks.md ----------

def find_task(lines, task_id):
    """Return (start, end, indent) of the task block, end exclusive."""
    for i, line in enumerate(lines):
        m = TASK_RE.match(line)
        if m and m.group(2) == task_id:
            indent = len(m.group(1))
            j = i + 1
            while j < len(lines):
                nxt = lines[j]
                if nxt.strip():
                    cur_indent = len(nxt) - len(nxt.lstrip())
                    if cur_indent <= indent:
                        break
                j += 1
            return i, j, indent
    raise NotFound(f"task {task_id!r} not found in tasks.md")


def own_header(lines, start, end):
    """Lines of a block before its first nested task line (the task's own metadata)."""
    out = [lines[start]]
    for k in range(start + 1, end):
        if TASK_RE.match(lines[k]):
            break
        out.append(lines[k])
    return out


def parent_of(lines, task_id, start):
    if "." not in task_id:
        return None
    parent_id = task_id.rsplit(".", 1)[0]
    try:
        ps, pe, _ = find_task(lines, parent_id)
    except NotFound:
        return None
    return ps, pe


def cited_requirements(header_lines):
    """Map requirement number -> set of cited criteria, or None meaning the whole requirement."""
    cited = {}
    text = " ".join(header_lines)
    for m in re.finditer(r"_Requirements:\s*([^_]+)_", text):
        for tok in re.findall(r"\d+(?:\.\d+)?", m.group(1)):
            if "." in tok:
                n, c = tok.split(".")
                if cited.get(int(n), set()) is not None:
                    cited.setdefault(int(n), set()).add(int(c))
            else:
                cited[int(tok)] = None
    return cited


# ---------- requirements.md ----------

def requirement_section(lines, n):
    start = None
    for i, line in enumerate(lines):
        m = REQ_HEAD_RE.match(line)
        if m and int(m.group(1)) == n:
            start = i
            break
    if start is None:
        raise NotFound(f"Requirement {n} not found in requirements.md")
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if REQ_HEAD_RE.match(lines[j]) or lines[j].startswith("## "):
            end = j
            break
    return start, end


def render_requirement(lines, n, criteria, full):
    start, end = requirement_section(lines, n)
    body = lines[start:end]
    out = []
    kept = omitted = 0
    for line in body:
        m = CRIT_RE.match(line)
        if m and criteria is not None and not full:
            if int(m.group(1)) in criteria:
                out.append(line)
                kept += 1
            else:
                omitted += 1
        else:
            if m:
                kept += 1
            out.append(line)
    while out and not out[-1].strip():
        out.pop()
    if omitted:
        out.append(f"({omitted} other acceptance criteria of Requirement {n} omitted; "
                   f"read requirements.md lines {start + 1}-{end} for all of them)")
    if criteria:
        missing = sorted(c for c in criteria if not any(
            (CRIT_RE.match(l) and int(CRIT_RE.match(l).group(1)) == c) for l in body))
        if missing:
            out.append(f"(WARNING: criteria {', '.join(f'{n}.{c}' for c in missing)} cited but not found)")
    return start + 1, end, "\n".join(out)


# ---------- design.md ----------

def region(lines, h2):
    start = None
    for i, line in enumerate(lines):
        if line.startswith("## ") and line[3:].strip() == h2:
            start = i
            break
    if start is None:
        raise NotFound(f"design.md section '## {h2}' not found")
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    return start, end


def sub_section(lines, h2, pattern):
    rs, re_ = region(lines, h2)
    rx = re.compile(pattern)
    start = None
    for i in range(rs, re_):
        if rx.match(lines[i]):
            start = i
            break
    if start is None:
        raise NotFound(f"design.md: heading matching {pattern!r} not found under '## {h2}'")
    end = re_
    for j in range(start + 1, re_):
        if lines[j].startswith("### "):
            end = j
            break
    return start, end


def design_component(lines, n):
    s, e = sub_section(lines, "Components and Interfaces", rf"^### {n}\. ")
    return s + 1, e, "\n".join(lines[s:e]).rstrip()


def design_property(lines, n):
    s, e = sub_section(lines, "Correctness Properties", rf"^### Property {n}:")
    return s + 1, e, "\n".join(lines[s:e]).rstrip()


def design_amendment(lines):
    s, e = region(lines, "Design Amendment A (supersedes conflicting text)")
    return s + 1, e, "\n".join(lines[s:e]).rstrip()


# ---------- main ----------

def main():
    ap = argparse.ArgumentParser(description="Print only the spec text one task needs.")
    ap.add_argument("task", nargs="?", help="task id from tasks.md, e.g. 12.2")
    ap.add_argument("--req", action="append", default=[], metavar="N[.C]",
                    help="add requirement N (all criteria) or one criterion N.C; repeatable")
    ap.add_argument("--design", action="append", default=[], metavar="N",
                    help="add design component N; repeatable")
    ap.add_argument("--property", action="append", default=[], metavar="N",
                    help="add correctness property N; repeatable")
    ap.add_argument("--full-req", action="store_true", help="print whole requirement sections, not only cited criteria")
    ap.add_argument("--no-design", action="store_true", help="skip design components and properties")
    ap.add_argument("--amendment", action="store_true", help="also print Design Amendment A")
    ap.add_argument("--spec", default=DEFAULT_SPEC_NAME, metavar="NAME",
                    help="spec name under .kiro/specs/ (default: %(default)s)")
    ap.add_argument("--spec-dir", default=None, help="folder holding the three spec files (overrides --spec)")
    ap.add_argument("--out", help="write to this file instead of stdout")
    ap.add_argument("--warn-chars", type=int, default=40000, help="warn on stderr above this many characters")
    args = ap.parse_args()

    if not (args.task or args.req or args.design or args.property):
        ap.error("give a task id, or at least one of --req, --design, --property")

    if args.spec_dir:
        spec = Path(args.spec_dir)
    else:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", args.spec):
            print(f"error: bad spec name {args.spec!r}", file=sys.stderr)
            return 2
        spec = ROOT / ".kiro" / "specs" / args.spec
    try:
        req_lines = read_lines(spec / "requirements.md")
        design_lines = read_lines(spec / "design.md")
    except NotFound as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    parts = []   # (label, text)
    sizes = []   # (label, chars)

    cited, comps, props = {}, [], []
    try:
        if args.task:
            task_lines = read_lines(spec / "tasks.md")
            s, e, _ = find_task(task_lines, args.task)
            own = own_header(task_lines, s, e)
            parent = parent_of(task_lines, args.task, s)
            block = task_lines[s:e]
            parts.append((f"tasks.md lines {s + 1}-{e}", "\n".join(block).rstrip()))
            header = list(own)
            scope_text = " ".join(block)
            if parent:
                ps, pe = parent
                p_own = own_header(task_lines, ps, pe)
                header_parent = p_own
                parts.insert(0, (f"tasks.md lines {ps + 1}-{ps + len(p_own)} (parent header)", "\n".join(p_own).rstrip()))
                scope_text += " " + " ".join(task_lines[ps:pe])
            else:
                header_parent = []
            cited = cited_requirements(header) or cited_requirements(header_parent)
            top = " ".join(header_parent + header)
            for m in COMPONENT_RE.finditer(top):
                comps += ids(m.group(1))
            for m in PROPERTY_RE.finditer(scope_text):
                props += ids(m.group(1))
        for tok in args.req:
            if "." in tok:
                n, c = tok.split(".", 1)
                if cited.get(int(n), set()) is not None:
                    cited.setdefault(int(n), set()).add(int(c))
            else:
                cited[int(tok)] = None
        for tok in args.design + args.property:
            if not ID_RE.fullmatch(tok):
                raise NotFound(f"bad component or property id {tok!r} (use a number such as 11 or A26)")
        comps += list(args.design)
        props += list(args.property)

        for n in sorted(cited):
            a, b, text = render_requirement(req_lines, n, cited[n], args.full_req)
            parts.append((f"requirements.md Requirement {n} (lines {a}-{b})", text))
        if not args.no_design:
            if args.amendment:
                a, b, text = design_amendment(design_lines)
                parts.append((f"design.md Design Amendment A (lines {a}-{b})", text))
            for n in sorted(set(comps), key=id_key):
                a, b, text = design_component(design_lines, n)
                parts.append((f"design.md component {n} (lines {a}-{b})", text))
            for n in sorted(set(props), key=id_key):
                a, b, text = design_property(design_lines, n)
                parts.append((f"design.md Property {n} (lines {a}-{b})", text))
    except NotFound as exc:
        sys.stderr.write(f"spec_slice: {exc}\n")
        return 2

    title = f"task {args.task}" if args.task else "ad hoc"
    out = [f"# Spec slice for {title}",
           "",
           "Generated by scripts/spec_slice.py from the spec files. Source of truth is the spec; where design.md and "
           "requirements.md disagree, requirements.md and Design Amendment A win. For anything not shown here, search "
           "and read a ranged section; do not read a whole spec file.",
           ""]
    for label, text in parts:
        out += [f"## {label}", "", text, ""]
        sizes.append((label, len(text)))
    result = "\n".join(out).rstrip() + "\n"

    if args.out:
        outp = Path(args.out)
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(result, encoding="utf-8")
    else:
        sys.stdout.write(result)

    total = len(result)
    full = sum(len("\n".join(read_lines(spec / n))) for n in ("requirements.md", "design.md", "tasks.md"))
    sys.stderr.write(f"spec_slice: {total} chars from {len(parts)} part(s); the three spec files total {full} chars\n")
    if total > args.warn_chars:
        sys.stderr.write(f"spec_slice: WARNING output is over {args.warn_chars} chars; consider --no-design or fewer --req\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

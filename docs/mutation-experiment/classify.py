import json, ast, sys, collections, re
sys.path.insert(0, "/tmp/mutexp")
from pathlib import Path
res = json.load(open("/tmp/mutexp/B_result.json"))
WT = Path("/tmp/mutexp/wt0")
rows = [(f, ln, op, st, patch) for s in res["shards"] for (f, ln, op, st, patch) in s["raw"]]
trees = {}; src = {}
def info(f):
    if f not in trees:
        src[f] = (WT/f).read_text().splitlines(); trees[f] = ast.parse("\n".join(src[f]))
    return trees[f]
def model_lines(f):
    t = info(f); out = set()
    for c in ast.walk(t):
        if isinstance(c, ast.ClassDef):
            bases = [ast.unparse(b) for b in c.bases]
            if any("BaseModel" in b or "RootModel" in b for b in bases) or any(isinstance(b, ast.Name) and b.id in MODELS.get(f, ()) for b in c.bases):
                for n in c.body:
                    if isinstance(n, (ast.AnnAssign, ast.Assign)):
                        out.update(range(n.lineno, n.end_lineno + 1))
    return out
MODELS = {}
def classify(f, ln, op, patch):
    info(f)
    if ln in model_lines(f): return "a_pydantic_decl"
    line = src[f][ln-1]
    if "ConfigDict" in line or "model_config" in line or "Field(" in line: return "a_pydantic_decl"
    # error / log message text: mutated token is a string literal inside a raise/log call or message kwarg
    stripped = line.strip()
    if stripped.startswith("@") or re.match(r"^(\w+)\s*=\s*(Literal|Annotated|Callable|StrictInt|Optional)\b", stripped) or re.match(r"^\w+\s*=\s*\w+\s*\|", stripped): return "a_pydantic_decl"
    if re.search(r"\b(\w*Error|Notice|ValueError)\(", stripped) and ("XX" in patch): return "b_message_text"
    if re.match(r"^[A-Z][A-Z0-9_]*\s*=\s*\"", stripped) and ln < 70: return "c_enum_member_value"
    if "XX" in patch and ('"XX' in patch or "'XX" in patch):
        tgt = None
        for n in ast.walk(trees[f]):
            if getattr(n, "lineno", None) and n.lineno <= ln <= getattr(n, "end_lineno", n.lineno):
                if isinstance(n, ast.Raise): return "b_message_text"
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("debug","info","warning","error","exception","critical","log"): return "b_message_text"
        if any(k in stripped for k in ("message", "detail", "reason", "log.", "logger.", "raise ")): return "b_message_text"
    if any(k in stripped for k in ("log.", "logger.", "logging.")): return "b_message_text"
    return "c_other"
if __name__ == "__main__":
    surv = [r for r in rows if r[3] == "bad_survived"]
    cls = collections.Counter(); per = collections.defaultdict(collections.Counter)
    for f, ln, op, st, patch in surv:
        c = classify(f, ln, op, patch); cls[c] += 1; per[f][c] += 1
    print("survivors (bad_survived):", len(surv), dict(cls))
    for f, c in per.items(): print(" ", f.split("/")[-1], dict(c))
    allm = collections.Counter(classify(f, ln, op, p) for f, ln, op, st, p in rows)
    print("all mutants by class:", dict(allm))
    if len(sys.argv) > 1:
        for f, ln, op, st, patch in surv:
            print(classify(f, ln, op, patch), f.split("/")[-1], ln, op, "|", src[f][ln-1].strip()[:90])

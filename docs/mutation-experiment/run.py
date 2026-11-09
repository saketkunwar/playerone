"""usage: run.py <tag> <profile> <examples> <nshards> <budget_s> [--keep-cache]
Parallel sharded mutation run for task 8.2 (experiment driver)."""
import sys, time, json, math, pickle, collections
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, "/tmp/mutexp")
from common import *

tag, profile, examples, nshards, budget = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5])
keep = "--keep-cache" in sys.argv
lines = gate_lines(); files = sorted(lines)
seed = seed_for(TASK, 1)
cnt = pickle.load(open("/tmp/mutexp/count_raw.pkl", "rb"))   # from Prototype A, used only to balance shards
by_file = collections.defaultdict(list)
for m in cnt: by_file[m.file].append(m.line)
total = len(cnt)
k = {f: 1 for f in files}
while sum(k.values()) < nshards:
    f = max(files, key=lambda f: len(by_file[f]) / k[f]); k[f] += 1
chunks = []   # [file, first_line, last_line, n_expected]
for f in files:
    ls = sorted(by_file[f]); per = math.ceil(len(ls) / k[f]); starts = []
    i = 0
    while i < len(ls):
        starts.append(i); i += per
        while i < len(ls) and ls[i] == ls[i-1]: i += 1     # never split mutants of one line
    for n, si in enumerate(starts):
        ei = starts[n+1] if n+1 < len(starts) else len(ls)
        a = 1 if n == 0 else ls[si]
        b = 10**9 if n+1 == len(starts) else ls[ei] - 1
        chunks.append([f, a, b, ei - si])
print("chunks", chunks, flush=True)

def work(i):
    f, a, b, n = chunks[i]
    wt = Path(f"/tmp/mutexp/{tag}_s{i}")
    if not (keep and wt.exists()):
        make_copy(wt)
    else:
        restore_sources(wt, files)
    scratch = wt
    pf = wt / "chunk.patch"; pf.write_text(patch_range(WT0, f, a, b))
    env = env_for(wt, scratch, seed, examples)
    cmd = mutmut_cmd([f], pf, runner_for(wt, profile, seed))
    t = time.time()
    rc, to, el = run_budget(cmd, wt, env, budget, f"/tmp/mutexp/{tag}_s{i}.log")
    if to: restore_sources(wt, files)
    jrc, out, err = junit(wt, env)
    raw = pm.parse_junit(out, wt) if jrc == 0 and out else []
    return dict(shard=i, file=f, a=a, b=b, expected=n, rc=rc, timeout=to, wall=el, junit_rc=jrc,
                raw=[(m.file, m.line, m.operator, m.status, m.patch) for m in raw])

t0 = time.time()
with ThreadPoolExecutor(max_workers=min(7, len(chunks))) as ex:
    res = list(ex.map(work, range(len(chunks))))
wall = time.time() - t0
json.dump(dict(tag=tag, profile=profile, examples=examples, wall=wall, shards=res), open(f"/tmp/mutexp/{tag}_result.json", "w"))
allraw = [normalize.RawMutant("mutmut", *r[:2], r[2], r[3], r[4]) for s in res for r in s["raw"]]
st = collections.Counter(r.status for r in allraw)
muts = normalize.filter_to_lines(normalize.normalize(allraw), lines)
out = normalize.summarize(muts, 0.85)
print(f"TOTAL wall {wall:.1f}s; raw mutants {len(allraw)} statuses {dict(st)}")
for s in res: print(f"  shard {s['shard']} {s['file']}:{s['a']}-{s['b']} expected {s['expected']} got {len(s['raw'])} wall {s['wall']:.1f}s timeout={s['timeout']} rc={s['rc']}")
untested = st.get("untested", 0)
tested = out.mutants_total - untested
print(f"gate-style (untested counted as NO_COVERAGE): total {out.mutants_total} killed {out.killed} rate {out.mutation_kill_rate} survivors+nocov {len(out.surviving_mutants)}")
if out.mutants_total:
    print(f"tested {tested} killed {out.killed} survived {tested-out.killed} untested {untested}; rate over tested {out.killed/max(tested,1):.4f}")

"""usage: rerun.py <tag> <profile> <examples|0> <which: nonkilled|killed_sample|all> [sample_n]
Re-test mutants of a finished run (cache in /tmp/mutexp/<tag>_s*) under another profile, by `mutmut apply` + wrapper pytest."""
import sys, sqlite3, random, json, subprocess, time, glob, shutil, collections
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, "/tmp/mutexp")
from common import *
tag, profile, examples, which = sys.argv[1], sys.argv[2], int(sys.argv[3]), sys.argv[4]
sample_n = int(sys.argv[5]) if len(sys.argv) > 5 else 30
seed = seed_for(TASK, 1); random.seed(7)
lines = gate_lines(); files = sorted(lines)
shards = sorted(glob.glob(f"/tmp/mutexp/{tag}_s[0-9]"))
def one(sd):
    wt = Path(sd); db = sqlite3.connect(wt/".mutmut-cache")
    rows = db.execute("select m.id, m.status, s.filename, l.line_number from Mutant m join Line l on m.line=l.id join SourceFile s on l.sourcefile=s.id").fetchall()
    if which == "survived": pick = [r for r in rows if r[1] == "bad_survived"]
    elif which == "nonkilled": pick = [r for r in rows if r[1] in ("bad_survived", "ok_suspicious")]
    elif which == "killed_sample": pick = random.sample([r for r in rows if r[1] in ("ok_killed", "bad_timeout")], min(sample_n, len([r for r in rows if r[1] in ("ok_killed","bad_timeout")])))
    else: pick = rows
    env = env_for(wt, wt, seed, examples or None); out = []
    runner = runner_for(wt, profile, seed, plugin_extra=bool(examples))
    t0 = time.time()
    for (mid, st, fn, ln) in pick:
        a = subprocess.run([PY, "-m", "mutmut", "apply", str(mid)], cwd=wt, env=env, capture_output=True, text=True)
        t = time.time()
        r = subprocess.run(runner, shell=True, cwd=wt, env=env, capture_output=True, text=True)
        el = time.time() - t
        shutil.copyfile(WT0/fn, wt/fn)
        out.append(dict(shard=sd, id=mid, file=fn, line=ln, was=st, rc=r.returncode, secs=round(el, 2), applied=a.returncode == 0))
    return out, time.time() - t0
t0 = time.time()
with ThreadPoolExecutor(7) as ex: res = list(ex.map(one, shards))
allr = [x for o, _ in res for x in o]
json.dump(allr, open(f"/tmp/mutexp/rerun_{tag}_{profile}_{which}.json", "w"))
print(f"rerun {tag} {profile} {which}: {len(allr)} mutants, wall {time.time()-t0:.1f}s; per shard wall {[round(w) for _,w in res]}")
c = collections.Counter((x["was"], "killed(rc1)" if x["rc"] == 1 else f"rc{x['rc']}") for x in allr); print(dict(c))
print("not applied:", sum(1 for x in allr if not x["applied"]))

import sys, time, collections
sys.path.insert(0, "/tmp/mutexp")
from common import *
lines = gate_lines(); files = sorted(lines); print("files", files)
wt = make_copy("/tmp/mutexp/count"); Path("/tmp/mutexp/count.patch").write_text(patch_all(lines))
env = env_for(wt, "/tmp/mutexp", 1)
t=time.time()
rc, to, el = run_budget(mutmut_cmd(files, "/tmp/mutexp/count.patch", "true"), wt, env, 400, "/tmp/mutexp/count.log")
print("mutmut run rc", rc, "timeout", to, f"{el:.1f}s")
rc, out, err = junit(wt, env); print("junit rc", rc, len(out))
raw = pm.parse_junit(out, wt)
c = collections.Counter(m.file for m in raw); print(dict(c), "total", len(raw))
c2 = collections.Counter(m.file for m in raw if m.line in lines.get(m.file, ())); print("on changed lines", dict(c2))
import pickle; pickle.dump(raw, open("/tmp/mutexp/count_raw.pkl","wb"))

#!/bin/bash
cd /tmp/mutexp/wt0
export PYTHONPATH=/tmp/mutexp/wt0/src:/tmp/mutexp PYTHONDONTWRITEBYTECODE=1
T=tests/prop""erties/python/8.2
/home/saket/playerone/.venv/bin/python -P -m pytest -q -p no:cacheprovider -p capme_verification.pytest_capme -p capme_mut_plugin --hypothesis-seed=1 --hypothesis-profile=${1:-capme-mut} --durations=10 $T 2>&1 | tail -25
grep -n "settings\|max_examples" $T/*.py | head -20
ls $T

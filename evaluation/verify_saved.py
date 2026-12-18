"""Recompute the saved comparison without any network requests or API key."""
from pathlib import Path
import hashlib
import json
from statistics import mean

root = Path(__file__).resolve().parent
raw = (root / 'cases.json').read_bytes()
cases = json.loads(raw)
report = json.loads((root / 'reports/gemini.json').read_bytes())
assert report['sha256'] == hashlib.sha256(raw).hexdigest()
for name in ('v1', 'v2'):
    run = report['runs'][name]
    rows = run['rows']
    assert len(rows) == len(cases) == 56
    summary = run['summary']
    checks = []
    labels = ['Hot', 'Warm', 'Cold']
    matrix = [[0]*4 for _ in labels]
    for case, row in zip(cases, rows):
        expected = case['expected']
        assert row['id'] == case['id'] and row['expected'] == expected
        assert row['identity'] and row['replay'] and not row['error']
        assert row['route'] == expected['route']
        if 'match' in case:
            continue
        matrix[labels.index(expected['label'])][(labels+[None]).index(row['label'])] += 1
        if expected['route'] == 'stop':
            continue
        for field, target in expected['fields'].items():
            actual = row['fields'][field]
            checks.append((target, actual))
            if target != actual:
                print(name, row['id'], field, repr(target), repr(actual))
    assert matrix == summary['matrix'] == [[10,0,0,0],[0,15,0,0],[0,0,28,0]]
    assert len(checks) == 204
    assert mean(a==b for a,b in checks) == summary['extraction']
    assert mean(a==b for a,b in checks if a not in [None,'unknown']) == summary['known']
    assert round(mean(row['ms'] for row in rows),2) == summary['latency']
    print(name, 'verified', sum(a==b for a,b in checks), 'of', len(checks))

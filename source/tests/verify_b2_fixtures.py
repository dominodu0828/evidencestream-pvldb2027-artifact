"""Run the machine-readable B2 minimal-acceptance fixtures.

Modes:
  --harness METHOD[,METHOD...]   run existing reference methods against the
                                 fixtures (executability/consistency check;
                                 NOT a B2 result).
  --adapter MODULE.CLASS         run a real B2 adapter implementing
                                 update/read/log_count/close against every
                                 fixture (contract §8 acceptance). Without it,
                                 the B2 acceptance is NOT_RUN.

Per fixture and method, every step compares: action (accepted/replay/rejected),
accepted-log count, and the COMPLETE canonical output for every query. Any
mismatch fails with a saved counterexample and nonzero exit.
"""
import argparse, csv, datetime, hashlib, importlib, json, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from engines import B0, B1, Candidate

METHODS = {'B0_full_sql': B0, 'B1_indexed_partition': B1, 'C_delta': Candidate}
FIXDIR = ROOT / 'experiments' / 'b2_fixtures_v1'


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


class HarnessWrapper:
    def __init__(self, cls, db, universe, queries):
        self.eng = cls(db, universe, queries)
    def update(self, e):
        try:
            return True if self.eng.update(e) else 'replay'
        except ValueError:
            return 'rejected'
    def read(self):
        return self.eng.read()
    def log_count(self):
        return len(self.eng.log.history())
    def close(self):
        self.eng.close()


class AdapterWrapper:
    def __init__(self, adapter, db, universe, queries):
        self.eng = adapter(db, universe, queries)
    def update(self, e):
        return self.eng.update(e)  # must return True | 'replay' | 'rejected'
    def read(self):
        return self.eng.read()
    def log_count(self):
        return self.eng.log_count()
    def close(self):
        self.eng.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--adapter', help='module.Class implementing the B2 admission contract')
    ap.add_argument('--harness', default='B0_full_sql,B1_indexed_partition,C_delta')
    ap.add_argument('--run-dir')
    args = ap.parse_args()

    run = pathlib.Path(args.run_dir).resolve() if args.run_dir else ROOT / 'runs' / (
        'b2_fixture_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    run.mkdir(parents=True, exist_ok=False)
    manifest_path = FIXDIR / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))

    # Automatic fixture integrity check: every fixture file must match the
    # SHA-256 recorded in the frozen manifest before any execution.
    hash_mismatches = []
    for fx_id, meta in manifest['fixtures'].items():
        fp = FIXDIR / f'{fx_id}.json'
        actual = hashlib.sha256(fp.read_bytes()).hexdigest()
        if actual != meta['sha256']:
            hash_mismatches.append({'fixture': fx_id, 'expected': meta['sha256'], 'actual': actual})
    if hash_mismatches:
        (run / 'fixture_hash_mismatch.json').write_text(json.dumps(hash_mismatches, indent=2),
                                                        encoding='utf-8')
        raise SystemExit(f'fixture hash mismatch: {hash_mismatches}; run evidence in {run}')

    targets = []
    for name in [x.strip() for x in args.harness.split(',') if x.strip()]:
        targets.append((name, 'HARNESS', lambda db, u, q, n=name: HarnessWrapper(METHODS[n], db, u, q)))
    if args.adapter:
        module_name, cls_name = args.adapter.rsplit('.', 1)
        cls = getattr(importlib.import_module(module_name), cls_name)
        targets.append((args.adapter, 'B2', lambda db, u, q: AdapterWrapper(cls, db, u, q)))

    rows, failures = [], []
    for fx_id, meta in manifest['fixtures'].items():
        fx = json.loads((FIXDIR / f'{fx_id}.json').read_text(encoding='utf-8'))
        for name, kind, factory in targets:
            db = run / f'{fx_id}_{name.replace(".", "_")}.sqlite'
            if db.exists():
                db.unlink()
            w = factory(db, fx['universe'], fx['queries'])
            evidence = []
            ok = True
            for step in fx['expected']:
                if step['step'] == 0:
                    action, log_count = 'initial', 0
                else:
                    e = fx['events'][step['step'] - 1]
                    action = w.update(e)
                    if action is True: action = 'accepted'
                    log_count = w.log_count()
                snap = {k: list(v) for k, v in w.read().items()}
                match = (action == step['action'] and log_count == step['accepted_log_count']
                         and canonical(snap) == canonical(step['outputs']))
                ok = ok and match
                rows.append(dict(fixture=fx_id, method=name, kind=kind, step=step['step'],
                                 action=action, expected_action=step['action'],
                                 log_count=log_count, expected_log_count=step['accepted_log_count'],
                                 output_match=match))
                evidence.append(dict(step=step['step'], action=action, log_count=log_count,
                                     outputs=snap, match=match))
                if not match:
                    failures.append(dict(fixture=fx_id, method=name, step=step['step'],
                                         expected=step, actual=dict(action=action,
                                                                    log_count=log_count, outputs=snap)))
                    break
            w.close()
            (run / f'{fx_id}_{name.replace(".", "_")}.evidence.json').write_text(
                json.dumps(evidence, indent=2), encoding='utf-8')

    with (run / 'fixture_checks.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    status = 'PASSED' if not failures else 'FAILED'
    b2_targets = [t[0] for t in targets if t[1] == 'B2']
    (run / 'run_manifest.json').write_text(json.dumps({
        'command': [sys.executable, *sys.argv], 'exit_code': 1 if failures else 0,
        'status': status, 'checks': len(rows), 'fixtures': len(manifest['fixtures']),
        'fixture_hash_check': 'PASSED' if not hash_mismatches else 'FAILED',
        'targets': [dict(name=t[0], kind=t[1]) for t in targets],
        'b2_acceptance': ('EXECUTED' if b2_targets else 'NOT_RUN_NO_ADAPTER'),
        'fixtures_manifest_sha256': hashlib.sha256((FIXDIR / 'manifest.json').read_bytes()).hexdigest(),
    }, indent=2), encoding='utf-8')
    if failures:
        (run / 'first_failure.json').write_text(json.dumps(failures[0], indent=2), encoding='utf-8')
    print(json.dumps({'run': str(run), 'status': status, 'checks': len(rows),
                      'b2_acceptance': 'EXECUTED' if b2_targets else 'NOT_RUN_NO_ADAPTER',
                      'failures': len(failures)}))
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()

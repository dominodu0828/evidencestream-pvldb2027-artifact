"""Verify exact frozen benchmark inputs and emit complete per-arrival output evidence."""
import argparse
import csv
import datetime
import hashlib
import json
import pathlib
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from engines import B0, B1, Candidate

METHODS = {cls.name: cls for cls in (B0, B1, Candidate)}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def source_hashes(with_b2, bound):
    paths = [ROOT / 'src' / 'engines.py', ROOT / 'src' / 'truth_v1.sql', pathlib.Path(__file__).resolve()]
    if with_b2:
        paths.extend(ROOT / 'src' / name for name in ('feldera_adapter.py', 'feldera_program.sql'))
    if bound:
        paths.append(ROOT / 'experiments/b2_runtime.py')
    return {p.relative_to(ROOT).as_posix(): sha256_bytes(p.read_bytes()) for p in paths}


def output_record(arrival, event, action, output):
    payload = canonical(output).encode('utf-8')
    return {
        'arrival_index': arrival,
        'event_id': None if event is None else event['event_id'],
        'action': action,
        'output': output,
        'output_sha256': sha256_bytes(payload),
    }, payload


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--workload-manifest', required=True)
    parser.add_argument('--run-dir')
    parser.add_argument('--scenario', action='append', default=[])
    parser.add_argument('--b2', action='store_true', help='Include the real fixed-version Feldera adapter')
    parser.add_argument('--barrier-evidence', type=pathlib.Path, help='Verified Feldera barrier provenance JSON')
    parser.add_argument('--runtime-binding', type=pathlib.Path, help='Pin the formal executable and exact runtime configuration')
    args = parser.parse_args()

    methods = dict(METHODS)
    if args.b2:
        from feldera_adapter import FelderaAdapter
        if args.barrier_evidence is None:
            parser.error('--b2 requires --barrier-evidence')
        barrier_bytes = args.barrier_evidence.read_bytes()
        barrier = json.loads(barrier_bytes)
        methods['B2_feldera'] = FelderaAdapter
        if args.runtime_binding:
            sys.path.insert(0,str(ROOT/'experiments'))
            from b2_runtime import checked_binding
            runtime, runtime_sha = checked_binding(args.runtime_binding)
    elif args.runtime_binding:
        parser.error('--runtime-binding requires --b2')

    workload_manifest_path = pathlib.Path(args.workload_manifest).resolve()
    workload_manifest = json.loads(workload_manifest_path.read_text(encoding='utf-8'))
    run = pathlib.Path(args.run_dir).resolve() if args.run_dir else ROOT / 'runs' / (
        'frozen_correctness_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    run.mkdir(parents=True, exist_ok=False)
    (run / 'outputs').mkdir()

    selected = args.scenario or list(workload_manifest['files'])
    unknown = set(selected) - set(workload_manifest['files'])
    if unknown:
        raise ValueError(f'unknown scenarios: {sorted(unknown)}')

    sources = source_hashes(args.b2, args.runtime_binding is not None)
    semantics_sha256 = sha256_bytes((ROOT / 'SEMANTICS_V1.md').read_bytes())
    rows = []
    coverage = {
        'status': 'IN_PROGRESS',
        'protocol': 'FROZEN_INPUT_CORRECTNESS_V1',
        'manifest_version': 2,
        'manifest_note': 'v2 adds per-method output/oracle JSONL file hashes (v1 coverage '
                         'manifests are preserved and not rewritten).',
        'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'command': [sys.executable, *sys.argv],
        'workload_manifest_path': str(workload_manifest_path),
        'workload_manifest_sha256': sha256_bytes(workload_manifest_path.read_bytes()),
        'semantics_sha256': semantics_sha256,
        'sources': sources,
        'implementation_sha256': sha256_bytes(canonical(sources).encode('utf-8')),
        'methods': list(methods),
        'b2': 'IN_PROGRESS' if args.b2 else 'PENDING',
        'checks_include_b0_self_comparisons': True,
        'scenarios': {},
    }

    if args.b2:
        coverage['barrier'] = {'sha256': sha256_bytes(barrier_bytes), 'evidence': barrier}
        (run / 'barrier-evidence.json').write_bytes(barrier_bytes)
    if args.runtime_binding:
        coverage['runtime_binding'] = runtime
        coverage['runtime_binding_sha256'] = runtime_sha
        (run / 'runtime-binding.json').write_bytes(args.runtime_binding.read_bytes())

    for scenario in selected:
        meta = workload_manifest['files'][scenario]
        input_path = workload_manifest_path.parent / f'{scenario}.json'
        input_bytes = input_path.read_bytes()
        input_sha256 = sha256_bytes(input_bytes)
        if input_sha256 != meta['sha256']:
            raise AssertionError(f'input hash mismatch: {scenario}')
        workload = json.loads(input_bytes)
        frozen_input = run / 'outputs' / f'{scenario}.input.json'
        frozen_input.write_bytes(input_bytes)
        scenario_dir = run / 'outputs' / scenario
        scenario_dir.mkdir()
        db_paths = {name: run / f'{scenario}_{name}.sqlite' for name in methods}
        engine_args = (workload['universe'], workload['queries'])
        engines = {name: cls(db_paths[name], *engine_args) for name, cls in methods.items()}
        if args.runtime_binding:
            from b2_runtime import ProcessAccounting
            process_accounting = ProcessAccounting(runtime)
            active = process_accounting.prove_active()
        files = {name: (scenario_dir / f'{name}.jsonl').open('w', encoding='utf-8') for name in methods}
        mismatches = []
        final_hashes = {}
        action_counts = {name: {'accepted': 0, 'replay': 0, 'rejected': 0} for name in methods}
        try:
            initial = engines['B0_full_sql'].read()
            for name, engine in engines.items():
                record, payload = output_record(0, None, 'initial', engine.read())
                files[name].write(canonical(record) + '\n')
                match = payload == canonical(initial).encode('utf-8')
                rows.append(dict(scenario=scenario, arrival_index=0, event_id='', method=name,
                                 action='initial', match=match, expected_digest=sha256_bytes(canonical(initial).encode('utf-8')),
                                 actual_digest=record['output_sha256'], evidence=str(files[name].name)))
                if not match:
                    mismatches.append(rows[-1])

            for arrival, event in enumerate(workload['events'], 1):
                actions = {}
                for name, engine in engines.items():
                    try:
                        accepted = engine.update(event)
                        if accepted is True:
                            actions[name] = 'accepted'
                        elif accepted is False or accepted == 'replay':
                            actions[name] = 'replay'
                        elif name == 'B2_feldera' and accepted == 'rejected':
                            actions[name] = 'rejected'
                        else:
                            raise RuntimeError(f'invalid admission result from {name}: {accepted!r}')
                    except ValueError:
                        if name == 'B2_feldera':
                            raise
                        actions[name] = 'rejected'
                    action_counts[name][actions[name]] += 1
                if args.b2 and engines['B2_feldera'].log_count() != action_counts['B0_full_sql']['accepted']:
                    raise AssertionError(f'B2 accepted-log count mismatch: {scenario} arrival {arrival}')
                truth = engines['B0_full_sql'].read()
                truth_payload = canonical(truth).encode('utf-8')
                truth_digest = sha256_bytes(truth_payload)
                for name, engine in engines.items():
                    actual = engine.read()
                    record, payload = output_record(arrival, event, actions[name], actual)
                    files[name].write(canonical(record) + '\n')
                    match = payload == truth_payload and actions[name] == actions['B0_full_sql']
                    rows.append(dict(scenario=scenario, arrival_index=arrival, event_id=event['event_id'],
                                     method=name, action=actions[name], match=match,
                                     expected_digest=truth_digest, actual_digest=record['output_sha256'],
                                     evidence=(scenario_dir / f'{name}.jsonl').relative_to(run).as_posix()))
                    if not match:
                        mismatches.append(rows[-1])
                    final_hashes[name] = record['output_sha256']
        finally:
            for f in files.values():
                f.close()
            for engine in engines.values():
                engine.close()

        scenario_coverage = {
            'input_path': str(input_path),
            'input_file_sha256': input_sha256,
            'event_sequence_sha256': sha256_bytes(canonical(workload['events']).encode('utf-8')),
            'query_config_sha256': sha256_bytes(canonical({
                'universe': workload['universe'], 'queries': workload['queries']}).encode('utf-8')),
            'arrivals': len(workload['events']),
            'unique_events': len({e['event_id'] for e in workload['events']}),
            'methods': {},
        }
        if args.b2 and not mismatches:
            recovery = {}
            for name, cls in methods.items():
                recovered = cls(db_paths[name], *engine_args)
                try:
                    output = recovered.read()
                    digest = sha256_bytes(canonical(output).encode('utf-8'))
                    recovery[name] = {'output': output, 'output_sha256': digest}
                    if name == 'B2_feldera':
                        if args.runtime_binding:
                            recovery[name]['runtime'] = process_accounting.prove_active()
                        recovery[name].update(generation=recovered.generation,
                                              deployment_id=recovered.deployment_id,
                                              program_version=recovered._pipeline()['program_version'])
                    if digest != final_hashes.get('B0_full_sql') or digest != final_hashes.get(name):
                        mismatches.append(dict(scenario=scenario, method=name, phase='recovery',
                                               expected_digest=final_hashes.get('B0_full_sql'), actual_digest=digest))
                finally:
                    recovered.close()
            recovery_path = scenario_dir / 'recovery.json'
            recovery_path.write_text(canonical(recovery)+'\n', encoding='utf-8')
            b2_db = db_paths['B2_feldera']
            with sqlite3.connect(b2_db) as sql:
                accepted = action_counts['B0_full_sql']['accepted']
                proven = sql.execute(
                    "SELECT count(*) FROM accepted_events e JOIN deliveries d USING(seq) "
                    "WHERE d.state='derived_visible' AND d.step>0 AND e.durable_log_ack_ns>0 "
                    "AND e.durable_log_ack_ns<=d.input_accept_ack_ns "
                    "AND d.input_accept_ack_ns<=d.derived_visible_ack_ns AND d.token IS NOT NULL"
                ).fetchone()[0]
                if proven != 2*accepted:
                    mismatches.append(dict(scenario=scenario, method='B2_feldera', phase='completion',
                                           expected_proofs=2*accepted, actual_proofs=proven))
            scenario_coverage['recovery'] = {'path': recovery_path.relative_to(run).as_posix(),
                                             'sha256': sha256_bytes(recovery_path.read_bytes())}
            if args.runtime_binding:
                scenario_coverage['b2_initial_runtime'] = active
            scenario_coverage['b2_ack_log'] = {'path': b2_db.relative_to(run).as_posix(),
                                               'sha256': sha256_bytes(b2_db.read_bytes()),
                                               'triple_ack_rows': proven}
        for name in methods:
            evidence_path = scenario_dir / f'{name}.jsonl'
            oracle_path = scenario_dir / 'B0_full_sql.jsonl'
            scenario_coverage['methods'][name] = {
                'status': 'PASSED' if not mismatches else 'FAILED',
                'action_counts': action_counts[name],
                'final_output_sha256': final_hashes.get(name),
                'oracle_evidence': oracle_path.relative_to(run).as_posix(),
                'output_evidence': evidence_path.relative_to(run).as_posix(),
                # manifest v2: hash AND size of every evidence file are mandatory chain fields
                'output_evidence_sha256': sha256_bytes(evidence_path.read_bytes()),
                'output_evidence_bytes': evidence_path.stat().st_size,
                'oracle_evidence_sha256': sha256_bytes(oracle_path.read_bytes()),
                'oracle_evidence_bytes': oracle_path.stat().st_size,
            }
        coverage['scenarios'][scenario] = scenario_coverage
        coverage['status'] = 'FAILED' if mismatches else 'IN_PROGRESS'
        if args.b2 and mismatches:
            coverage['b2'] = 'FAILED'
        (run / 'coverage_manifest.json').write_text(json.dumps(coverage, indent=2), encoding='utf-8')
        if mismatches:
            (run / 'first_mismatch.json').write_text(json.dumps(mismatches[0], indent=2), encoding='utf-8')
            raise AssertionError(f'{len(mismatches)} mismatches in {scenario}; see {run}')

    with (run / 'correctness.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    coverage['status'] = 'PASSED'
    if args.b2:
        coverage['b2'] = 'PASSED'
    coverage['completed_utc'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    coverage['checks'] = len(rows)
    coverage['mismatches'] = 0
    (run / 'coverage_manifest.json').write_text(json.dumps(coverage, indent=2), encoding='utf-8')
    print(json.dumps({'run': str(run), 'coverage_manifest': str(run / 'coverage_manifest.json'),
                      'scenarios': len(selected), 'checks': len(rows), 'mismatches': 0,
                      'b2': coverage['b2']}, indent=2))


if __name__ == '__main__':
    main()

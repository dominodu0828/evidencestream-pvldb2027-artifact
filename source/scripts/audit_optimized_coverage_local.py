"""Independently validate received coverage bytes against original local evidence."""
import hashlib
import json
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'runs/codex_cloud_handoff_20261123_144725_169483'
BASE = RUN / 'optimized_functional_received'
DEST = RUN / 'optimized_functional_restored'
METHODS = {'B0_full_sql', 'B1_indexed_partition', 'C_delta', 'B2_feldera'}

def sha(data):
    return hashlib.sha256(data).hexdigest()

def canon(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()

def safe(base, name):
    p = PurePosixPath(name)
    assert not p.is_absolute() and '..' not in p.parts and ':' not in name and '\\' not in name
    target = (base / name).resolve()
    assert target.is_relative_to(base.resolve())
    return target

manifest = json.loads((BASE / 'MANIFEST.json').read_bytes())['files']
assert {p.relative_to(BASE).as_posix() for p in BASE.rglob('*') if p.is_file()} == set(manifest) | {'MANIFEST.json'}
for name, row in manifest.items():
    data = safe(BASE, name).read_bytes()
    assert len(data) == row['bytes'] and sha(data) == row['sha256'], name

groups = [
    ('fourway-old6', 'bench_workloads_v1', 'frozen_correctness_20261121_073619_099550', 15384),
    ('fourway-fix1seven', 'bench_workloads_v2_fix1_20261121_233227_178949', 'frozen_correctness_20261121_233831_283991', 17676),
]
assert not DEST.exists()
records, counts, recovery_checks, historical_comparisons = {}, 0, 0, 0
for group, workload_dir, history_run, expected_checks in groups:
    folder = BASE / group
    coverage = json.loads((folder / 'coverage_manifest.json').read_bytes())
    assert coverage['status'] == coverage['b2'] == 'PASSED' and coverage['mismatches'] == 0
    binding_raw = (BASE / 'runtime-binding.json').read_bytes()
    assert sha(binding_raw) == coverage['runtime_binding_sha256']
    assert json.loads(binding_raw) == coverage['runtime_binding']
    records[DEST / group / 'coverage_manifest.json'] = (folder / 'coverage_manifest.json').read_bytes()
    assert coverage['checks'] == expected_checks and set(coverage['methods']) == METHODS
    assert coverage['semantics_sha256'] == sha((ROOT / 'SEMANTICS_V1.md').read_bytes())
    for path, digest in coverage['sources'].items():
        source = safe(BASE / 'source', path)
        if not source.exists():
            assert path in ('src/engines.py', 'src/truth_v1.sql')
            source = safe(ROOT, path)
        raw_source = source.read_bytes()
        assert sha(raw_source) == digest, path
        records[safe(DEST / 'source', path)] = raw_source
    assert sha(canon(coverage['sources'])) == coverage['implementation_sha256']
    originals = ROOT / 'experiments' / workload_dir
    original_manifest = (originals / 'manifest.json').read_bytes()
    assert sha(original_manifest) == coverage['workload_manifest_sha256']
    assert set(json.loads(original_manifest)['files']) == set(coverage['scenarios'])
    previous_dir = ROOT / 'runs' / history_run
    previous = json.loads((previous_dir / 'coverage_manifest.json').read_bytes())
    assert previous['status'] == 'PASSED'
    group_checks = 0
    for scenario, meta in coverage['scenarios'].items():
        input_data = (originals / (scenario + '.json')).read_bytes()
        workload = json.loads(input_data)
        assert sha(input_data) == meta['input_file_sha256'] == previous['scenarios'][scenario]['input_file_sha256']
        assert sha(canon(workload['events'])) == meta['event_sequence_sha256']
        assert sha(canon({k: workload[k] for k in ('universe', 'queries')})) == meta['query_config_sha256']
        arrivals = len(workload['events'])
        assert arrivals == meta['arrivals'] == meta['unique_events']
        pack = json.loads((folder / 'packed' / (scenario + '.json')).read_bytes())
        assert len(pack['rows']) == arrivals + 1 and set(pack['queries']) == set(workload['queries'])
        rows = []
        for index, (event_id, action, values) in enumerate(pack['rows']):
            assert event_id == (None if index == 0 else workload['events'][index-1]['event_id'])
            assert action == ('initial' if index == 0 else 'accepted')
            output = dict(zip(pack['queries'], values, strict=True))
            for query, value in output.items():
                assert len(value) == 5 and all(type(v) is int for v in value[:4])
                assert value[3] == len({tuple(v) for v in workload['queries'][query]})
                assert value[4] == (value[2] / value[3] if value[3] else None)
            rows.append(dict(arrival_index=index, event_id=event_id, action=action,
                             output=output, output_sha256=sha(canon(output))))
        raw = b''.join(canon(row) + b'\n' for row in rows)
        old_meta = previous['scenarios'][scenario]['methods']['B0_full_sql']
        old_bytes = safe(previous_dir, old_meta['output_evidence']).read_bytes()
        assert sha(old_bytes) == old_meta['output_evidence_sha256']
        assert len(old_bytes) == old_meta['output_evidence_bytes']
        assert [json.loads(line) for line in old_bytes.splitlines()] == rows
        historical_comparisons += len(rows)
        assert set(meta['methods']) == METHODS
        for method, method_meta in meta['methods'].items():
            assert method_meta['status'] == 'PASSED'
            assert method_meta['action_counts'] == dict(accepted=arrivals, replay=0, rejected=0)
            for prefix in ('output', 'oracle'):
                assert sha(raw) == method_meta[prefix + '_evidence_sha256']
                assert len(raw) == method_meta[prefix + '_evidence_bytes']
            assert rows[-1]['output_sha256'] == method_meta['final_output_sha256']
            target = safe(DEST / group, method_meta['output_evidence'])
            records[target] = raw
            group_checks += len(rows)
        recovered_data = safe(folder, meta['recovery']['path']).read_bytes()
        assert sha(recovered_data) == meta['recovery']['sha256']
        records[safe(DEST / group, meta['recovery']['path'])] = recovered_data
        recovered = json.loads(recovered_data)
        assert set(recovered) == METHODS
        for result in recovered.values():
            assert result['output'] == rows[-1]['output']
            assert sha(canon(result['output'])) == result['output_sha256'] == rows[-1]['output_sha256']
            recovery_checks += 1
        assert recovered['B2_feldera']['generation'] == 2
    assert group_checks == expected_checks
    counts += group_checks

# Copy other frozen source bytes already verified by the package manifest.
for source in (BASE / 'source').rglob('*'):
    if source.is_file():
        records[DEST / 'source' / source.relative_to(BASE / 'source')] = source.read_bytes()
# Write only after all evidence comparisons pass. No received code is executed.
DEST.mkdir()
for path, raw in records.items():
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as f:
        f.write(raw)
result = dict(status='PASSED', archive_files_verified=len(manifest),
              method_jsonl_restored=sum(path.suffix == '.jsonl' for path in records), complete_output_checks=counts,
              historical_b0_rows_compared=historical_comparisons,
              recovery_output_checks=recovery_checks, failures=0,
              b2_sqlite_ack_rows_locally_verified=False,
              limitations=['SQLite originals remain in the full cloud archive; local review does not independently validate their ack rows.',
                           'This is evidence review and exact-byte reconstruction, not an engine rerun or a performance result.'])
(RUN / 'optimized_coverage_local_review.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result, indent=2))

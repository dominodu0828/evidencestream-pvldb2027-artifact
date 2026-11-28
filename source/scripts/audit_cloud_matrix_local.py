"""Audit returned formal matrix evidence without executing a benchmark or cloud code.

Inputs must first be hash-verified and any deduplicated output blobs restored.
Pair each --matrix with its --coverage in the same order; exclude smoke runs.
"""
import argparse
import csv
import hashlib
import json
import math
import statistics
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
METHODS = ['B0_full_sql', 'B1_indexed_partition', 'C_delta', 'B2_feldera']


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def read(path):
    return json.loads(path.read_bytes())


def contained(base, relative):
    rel = PurePosixPath(relative)
    assert not rel.is_absolute() and '..' not in rel.parts and ':' not in relative and '\\' not in relative
    result = (base / relative).resolve()
    assert result.is_relative_to(base.resolve())
    return result


def close(actual, expected):
    assert math.isfinite(actual) and math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-6), (actual, expected)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--matrix', type=Path, action='append', required=True)
    p.add_argument('--coverage', type=Path, action='append', required=True)
    p.add_argument('--sources', type=Path, required=True)
    p.add_argument('--receipt', type=Path, required=True)
    args = p.parse_args()
    assert len(args.matrix) == len(args.coverage) == 2
    totals = dict(jobs=0, measured=0, warmups=0, groups=0, scheduled_outputs=0,
                  recovery_outputs=0, timing_files=0, sqlite_files=0)
    group_results, bindings = [], []
    for matrix, coverage_dir in zip(args.matrix, args.coverage):
        manifest = read(matrix / 'run_manifest.json')
        coverage_raw = (coverage_dir / 'coverage_manifest.json').read_bytes()
        coverage = json.loads(coverage_raw)
        assert manifest['status'] == 'PASSED' and manifest['exit_code'] == 0
        assert manifest['repeats'] == 5 and manifest['warmups'] == 1
        assert manifest['methods'] == METHODS and manifest['b2'] == 'EXECUTED'
        assert manifest['coverage_manifest_sha256'] == sha(coverage_raw)
        assert coverage['status'] == coverage['b2'] == 'PASSED' and coverage['mismatches'] == 0
        assert manifest['semantics_sha256'] == coverage['semantics_sha256'] == sha((ROOT/'SEMANTICS_V1.md').read_bytes())
        assert manifest['implementation_sha256'] == coverage['implementation_sha256'] == sha(canonical(coverage['sources']))
        for path, digest in coverage['sources'].items():
            assert sha(contained(args.sources, path).read_bytes()) == digest, path
        for field, name in [('runner_sha256','run_matrix_v2.py'), ('child_sha256','bench_child_v2.py'),
                            ('protocol_sha256','BENCH_PROTOCOL_V2.md')]:
            assert manifest[field] == sha((args.sources/'experiments'/name).read_bytes())
        binding = manifest['runtime_binding']
        assert binding['pipeline']['program_config']['profile'] == 'optimized'
        assert binding['pipeline']['runtime_config']['workers'] == 1 and int(binding['http_workers']) == 4
        assert binding['completion_poll_seconds'] == .01 and binding['durability'] == 'D1_SQLite_WAL_FULL'
        assert manifest['runtime_binding_sha256'] == coverage['runtime_binding_sha256']
        for field, name in [('sql_sha256','src/feldera_program.sql'), ('adapter_sha256','src/feldera_adapter.py'),
                            ('runner_helper_sha256','experiments/b2_runtime.py')]:
            assert binding[field] == sha(contained(args.sources, name).read_bytes())
        bindings.append((manifest['runtime_binding_sha256'], binding))
        scenarios = manifest['scenarios']
        assert set(scenarios) == set(coverage['scenarios'])
        assert len(scenarios) in (6, 7)
        with (matrix/'bench.csv').open(encoding='utf-8', newline='') as f:
            rows = list(csv.DictReader(f))
        jobs = read(matrix/'jobs.json')
        assert jobs == manifest['jobs'] and len(jobs) == len(rows) == len(scenarios)*24
        expected_order = [(s, w, r, method) for s in scenarios for w,r in [(1,0),*[(0,r) for r in range(5)]]
                          for method in METHODS[r%4:]+METHODS[:r%4]]
        assert [(j['scenario'],j['warmup'],j['repeat'],j['method']) for j in jobs] == expected_order
        summary = read(matrix/'summary.json')
        collected, oracle_cache = {}, {}
        for job, row in zip(jobs, rows):
            s, method, warmup, repeat = (job[k] for k in ('scenario','method','warmup','repeat'))
            directory = contained(matrix, job['evidence'])
            metrics = read(directory/'metrics.json')
            process = read(directory/'process.json')
            assert job['exit_code'] == process['exit_code'] == 0 and metrics['status'] == 'PASSED'
            assert metrics['workload'] == row['scenario'] == s and metrics['method'] == method
            assert metrics['warmup'] == warmup and metrics['repeat'] == repeat
            assert row['method_order'] == '+'.join(METHODS[repeat%4:]+METHODS[:repeat%4])
            assert row['durability_mode'] == 'D1'
            for key, csv_value in row.items():
                if key in metrics:
                    value = metrics[key]
                    if isinstance(value, float):
                        close(float(csv_value), value)
                    else:
                        assert csv_value == ('' if value is None else str(value)), (job['evidence'],key)
            cm = coverage['scenarios'][s]
            for metric_key, expected in [('input_sha256',cm['input_file_sha256']),
                ('event_sequence_sha256',cm['event_sequence_sha256']), ('config_sha256',cm['query_config_sha256']),
                ('coverage_manifest_sha256',sha(coverage_raw)), ('semantics_sha256',manifest['semantics_sha256']),
                ('implementation_sha256',manifest['implementation_sha256'])]:
                assert metrics[metric_key] == expected
            n = cm['arrivals']
            stride = 16 if s == 'high_accept_f32_r16' else 1
            arrivals = list(range(stride,n+1,stride))
            if not arrivals or arrivals[-1] != n:
                arrivals.append(n)
            assert metrics['events'] == n and metrics['read_every'] == stride
            assert metrics['reads'] == metrics['expected_reads'] == len(arrivals) and metrics['last_read_arrival'] == n
            assert all(metrics[k] is True for k in ('scheduled_output_ok','final_oracle_ok','recovery_output_ok'))
            if s not in oracle_cache:
                om = cm['methods']['B0_full_sql']
                raw = contained(coverage_dir, om['output_evidence']).read_bytes()
                assert sha(raw) == om['output_evidence_sha256'] and len(raw) == om['output_evidence_bytes']
                oracle_cache[s] = {x['arrival_index']:x['output'] for x in map(json.loads,raw.splitlines())}
            outputs = [json.loads(x) for x in (directory/'outputs.jsonl').read_bytes().splitlines()]
            assert [x['arrival_index'] for x in outputs] == arrivals
            for output in outputs:
                assert output['oracle_match'] is True
                assert output['output'] == oracle_cache[s][output['arrival_index']]
                assert output['output_sha256'] == sha(canonical(output['output']))
            assert read(directory/'recovery_output.json') == oracle_cache[s][n]
            assert metrics['output_bytes'] == len(canonical(outputs[-1]['output']))
            assert metrics['output_bytes_total'] == sum(len(canonical(x['output'])) for x in outputs)
            close(metrics['stream_e2e_ms'],sum(metrics[k] for k in ('update_total_ms','read_total_ms','stream_unallocated_ms')))
            assert all(math.isfinite(metrics[k]) and metrics[k] >= 0 for k in
                       ('setup_ms','stream_e2e_ms','stream_unallocated_ms','shutdown_ms','recovery_ms','recovery_shutdown_ms'))
            assert metrics['lifecycle_total_ms'] >= sum(metrics[k] for k in ('setup_ms','stream_e2e_ms','shutdown_ms','recovery_ms','recovery_shutdown_ms'))
            if method == 'B2_feldera':
                assert metrics['runtime_binding_sha256'] == manifest['runtime_binding_sha256']
                assert metrics['pipeline_binary_sha256'] == binding['pipeline_executable_sha256']
                assert metrics['compilation_profile'] == 'optimized'
                for phase in ('online_pipeline_process','recovery_pipeline_process'):
                    assert metrics[phase]['executable_sha256'] == binding['pipeline_executable_sha256']
                assert metrics['completion_poll_seconds'] == .01
                ack = metrics['b2_triple_ack_counts_by_generation']
                assert len(ack) == 2 and ack[1][0] == ack[0][0]+1 and ack[0][1] == ack[1][1] == n
                assert 0 <= metrics['completion_sleep_ms'] <= metrics['completion_wait_ms'] <= metrics['update_total_ms']
            timing_path = directory/'timing_samples.jsonl'
            if timing_path.exists():
                samples = [json.loads(x) for x in timing_path.read_bytes().splitlines()]
                updates = [x for x in samples if x['kind']=='update']
                reads = [x for x in samples if x['kind']=='read']
                assert len(samples) == n+len(arrivals)
                assert [x['arrival_index'] for x in updates] == list(range(1,n+1))
                assert [x['arrival_index'] for x in reads] == arrivals
                close(sum(x['elapsed_ns'] for x in updates)/1e6,metrics['update_total_ms'])
                close(sum(x['elapsed_ns'] for x in reads)/1e6,metrics['read_total_ms'])
                totals['timing_files'] += 1
            totals['sqlite_files'] += int((directory/'state.sqlite').exists())
            totals['jobs'] += 1
            totals['warmups' if warmup else 'measured'] += 1
            totals['scheduled_outputs'] += len(outputs)
            totals['recovery_outputs'] += 1
            if not warmup:
                collected.setdefault(s+'/'+method,[]).append(metrics)
        assert set(summary) == set(collected)
        for key, data in collected.items():
            assert len(data) == summary[key]['repetitions'] == 5
            for field, value in summary[key].items():
                if field.endswith('_median'):
                    metric_field = field[:-7]
                    if value is None:
                        assert all(d[metric_field] is None for d in data)
                    else:
                        close(value,statistics.median(d[metric_field] for d in data))
        totals['groups'] += len(summary)
        group_results.append(dict(path=str(matrix),jobs=len(jobs),groups=len(summary),summary=summary))
    assert bindings[0] == bindings[1]
    assert (totals['jobs'],totals['warmups'],totals['measured'],totals['groups']) == (312,52,260,52)
    result = dict(status='PASSED',failures=0,counts=totals,groups=group_results,
                  runtime_binding_sha256=bindings[0][0],
                  limitations=['Evidence audit on Windows; not a new benchmark.',
                               'SQLite ack rows are not locally verified unless a separate DB audit receipt is present.',
                               'HTTP/polling and extra durable commits belong to the measured B2 adapter cost; no kernel speed inference.'])
    args.receipt.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],counts=totals,receipt=str(args.receipt)),indent=2))


if __name__ == '__main__':
    main()

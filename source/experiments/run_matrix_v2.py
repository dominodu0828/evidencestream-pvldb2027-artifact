"""Run the gated V2 matrix without deleting per-repetition raw evidence."""
import argparse
import sys
import csv
import datetime
import hashlib
import json
import pathlib
import statistics
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_METHODS = ['B0_full_sql', 'B1_indexed_partition', 'C_delta']
B2_METHOD = 'B2_feldera'
READ_EVERY = {'high_accept_f32_r16': 16}


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--workload-manifest', required=True)
    parser.add_argument('--coverage-manifest', required=True)
    parser.add_argument('--run-dir')
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--warmups', type=int, default=1)
    parser.add_argument('--scenario', action='append', default=[])
    parser.add_argument('--method', action='append', choices=[*DEFAULT_METHODS, B2_METHOD], default=[])
    parser.add_argument('--timeout-seconds', type=float, default=300)
    parser.add_argument('--with-b2', action='store_true')
    parser.add_argument('--runtime-binding', type=pathlib.Path)
    parser.add_argument('--linux-regression', type=pathlib.Path, help='Hash-linked Linux correctness receipt')
    parser.add_argument('--preflight-only', action='store_true', help='Validate all evidence and exit without timing')
    args = parser.parse_args()
    if (B2_METHOD in args.method) and not args.with_b2:
        parser.error('B2 requires --with-b2')
    if args.with_b2 and not (args.runtime_binding and args.linux_regression):
        parser.error('--with-b2 requires --runtime-binding and --linux-regression')
    if args.repeats <= 0 or args.warmups < 0:
        raise ValueError('repeats must be positive and warmups nonnegative')

    workload_manifest_path = pathlib.Path(args.workload_manifest).resolve()
    coverage_path = pathlib.Path(args.coverage_manifest).resolve()
    workload_manifest = json.loads(workload_manifest_path.read_text(encoding='utf-8'))
    coverage = json.loads(coverage_path.read_text(encoding='utf-8'))
    if coverage['status'] != 'PASSED':
        raise RuntimeError('exact-input correctness coverage has not passed')
    if coverage['workload_manifest_sha256'] != sha256_bytes(workload_manifest_path.read_bytes()):
        raise RuntimeError('coverage belongs to a different workload manifest')
    if coverage.get('manifest_version') != 2:
        raise RuntimeError(
            'coverage manifest must be version 2 (with per-method evidence hashes and byte '
            'counts). Re-run tests/verify_frozen_workloads.py to produce a v2 manifest; v1 '
            'coverage is preserved read-only and is not accepted for new formal runs.')
    REQUIRED = ('output_evidence', 'output_evidence_sha256', 'output_evidence_bytes',
                'oracle_evidence', 'oracle_evidence_sha256', 'oracle_evidence_bytes')
    for relative in ('src/engines.py', 'src/truth_v1.sql'):
        if coverage['sources'][relative] != sha256_bytes((ROOT / relative).read_bytes()):
            raise RuntimeError(f'implementation hash mismatch: {relative}')

    if sha256_bytes((ROOT / 'SEMANTICS_V1.md').read_bytes()) != coverage['semantics_sha256']:
        raise RuntimeError('current semantics hash mismatch')

    binding = None
    if args.with_b2:
        from b2_runtime import checked_binding, file_hash
        if coverage.get('b2')!='PASSED' or not coverage.get('runtime_binding_sha256'):
            raise RuntimeError('requires new four-way coverage bound to the optimized executable')
        binding_data = args.runtime_binding.read_bytes()
        binding = json.loads(binding_data)
        binding_sha = sha256_bytes(binding_data)
        if binding['pipeline']['program_config']['profile']!='optimized':
            raise RuntimeError('formal runtime binding requires the optimized profile')
        if coverage['runtime_binding']!=binding or coverage['runtime_binding_sha256']!=binding_sha:
            raise RuntimeError('coverage executable/profile/runtime binding differs from this run')
        if file_hash(binding['pipeline_executable'])!=binding['pipeline_executable_sha256']:
            raise RuntimeError('bound pipeline executable SHA-256 mismatch')
        required_b2_sources = ('src/feldera_adapter.py','src/feldera_program.sql',
                               'tests/verify_frozen_workloads.py','experiments/b2_runtime.py')
        if not set(required_b2_sources)<=coverage['sources'].keys():
            raise RuntimeError('coverage is missing a B2 implementation hash')
        if set(coverage['methods'])!={*DEFAULT_METHODS,B2_METHOD}:
            raise RuntimeError('four-way coverage is incomplete')
        for relative, digest in coverage['sources'].items():
            if file_hash(ROOT/relative)!=digest:
                raise RuntimeError(f'implementation hash mismatch: {relative}')
        regression = json.loads(args.linux_regression.read_bytes())
        regression_run = pathlib.Path(regression['run_manifest'])
        expected_regression = {'exit_code': 0, 'mismatches': 0, 'workloads': 19, 'checks': 17281}
        if regression.get('platform') != 'Linux' or any(
                regression.get(key) != value for key, value in expected_regression.items()):
            raise RuntimeError('complete Linux regression is required')
        if file_hash(regression_run) != regression['run_manifest_sha256']:
            raise RuntimeError('Linux regression evidence hash mismatch')
        regression_manifest = json.loads(regression_run.read_bytes())
        if any(regression_manifest.get(key) != regression[key] for key in expected_regression):
            raise RuntimeError('Linux regression manifest results differ from the receipt')
        for path in ('src/engines.py','src/truth_v1.sql'):
            if regression_manifest['sources'][path]!=coverage['sources'][path]:
                raise RuntimeError(f'Linux regression used different {path}')
        if regression_manifest['semantics_sha256']!=coverage['semantics_sha256']:
            raise RuntimeError('Linux regression used different semantics')

    import re as _re
    def check_evidence_chain(scenario, method, mc):
        for field in REQUIRED:
            if field not in mc:
                raise RuntimeError(f'coverage v2 missing required field {field}: {scenario}/{method}')
        for hash_field, bytes_field, path_field in (
                ('output_evidence_sha256', 'output_evidence_bytes', 'output_evidence'),
                ('oracle_evidence_sha256', 'oracle_evidence_bytes', 'oracle_evidence')):
            digest = mc[hash_field]
            if not (isinstance(digest, str) and _re.fullmatch(r'[0-9a-f]{64}', digest)):
                raise RuntimeError(f'coverage v2 {hash_field} is not 64-hex: {scenario}/{method}')
            evidence = coverage_path.parent / mc[path_field]
            data = evidence.read_bytes()
            if sha256_bytes(data) != digest:
                raise RuntimeError(f'{path_field} content hash mismatch: {scenario}/{method}')
            if mc[bytes_field] != len(data):
                raise RuntimeError(f'{bytes_field} does not match actual size: {scenario}/{method}')

    scenarios = args.scenario or list(workload_manifest['files'])
    methods = args.method or [*DEFAULT_METHODS, *([B2_METHOD] if args.with_b2 else [])]
    if args.with_b2 and set(methods)!={*DEFAULT_METHODS,B2_METHOD}:
        raise RuntimeError("four-way matrix must include all four methods")
    unknown = set(scenarios) - set(workload_manifest['files'])
    if unknown:
        raise ValueError(f'unknown scenarios: {sorted(unknown)}')
    for scenario in scenarios:
        if scenario not in coverage['scenarios']:
            raise RuntimeError(f'missing exact-input coverage: {scenario}')
        for method in methods:
            mc = coverage['scenarios'][scenario]['methods'].get(method, {})
            if mc.get('status') != 'PASSED':
                raise RuntimeError(f'missing method coverage: {scenario}/{method}')
            check_evidence_chain(scenario, method, mc)

    for scenario in scenarios:
        workload_path = workload_manifest_path.parent / f'{scenario}.json'
        if sha256_bytes(workload_path.read_bytes()) != coverage['scenarios'][scenario]['input_file_sha256']:
            raise RuntimeError(f'input hash mismatch: {scenario}')

    if args.with_b2:
        checked_binding(args.runtime_binding)

    if args.preflight_only:
        print(json.dumps({'preflight':'PASS','methods':methods,'scenarios':scenarios,'timing':'NOT_RUN'}))
        return
    if args.with_b2:
        import fcntl
        lock_path = pathlib.Path(binding['native_root'])/'fourway-matrix.lock'
        matrix_lock=lock_path.open('a')
        fcntl.flock(matrix_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)

    run = pathlib.Path(args.run_dir).resolve() if args.run_dir else ROOT / 'runs' / (
        'bench_matrix_v2_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    run.mkdir(parents=True, exist_ok=False)
    rows = []
    jobs = []
    for scenario in scenarios:
        workload_path = workload_manifest_path.parent / f'{scenario}.json'
        read_every = READ_EVERY.get(scenario, 1)
        schedule = [(warmup, repeat) for warmup in (1,) for repeat in range(args.warmups)]
        schedule += [(0, repeat) for repeat in range(args.repeats)]
        for warmup, repeat in schedule:
            order = methods[repeat % len(methods):] + methods[:repeat % len(methods)]
            for method in order:
                label = f'w{warmup}_r{repeat}_{method}'
                job_dir = run / scenario / label
                job_dir.mkdir(parents=True)
                command = [sys.executable, '-B', '-X', 'utf8',
                           str(ROOT / 'experiments' / 'bench_child_v2.py'), str(workload_path), method,
                           str(warmup), str(repeat), str(read_every), str(job_dir / 'state.sqlite'),
                           str(job_dir / 'metrics.json'), str(coverage_path)]
                if args.with_b2:
                    command.extend(['--runtime-binding',str(args.runtime_binding.resolve())])
                write_json(job_dir / 'command.json', {'argv': command, 'cwd': str(ROOT)})
                started = datetime.datetime.now(datetime.timezone.utc).isoformat()
                with (job_dir / 'stdout.log').open('wb') as stdout, (job_dir / 'stderr.log').open('wb') as stderr:
                    try:
                        result = subprocess.run(command, cwd=ROOT, stdout=stdout, stderr=stderr,
                                                timeout=args.timeout_seconds)
                        returncode = result.returncode
                    except subprocess.TimeoutExpired:
                        returncode = 124
                write_json(job_dir / 'process.json', {'started_utc': started,
                           'finished_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                           'exit_code': returncode})
                jobs.append({'scenario': scenario, 'method': method, 'warmup': warmup,
                             'repeat': repeat, 'exit_code': returncode,
                             'evidence': str(job_dir.relative_to(run))})
                write_json(run / 'jobs.json', jobs)
                if returncode != 0:
                    write_json(run / 'run_manifest.json', {
                        'status': 'FAILED', 'exit_code': returncode, 'command': [sys.executable, *sys.argv],
                        'failed_job': str(job_dir), 'jobs': jobs})
                    raise SystemExit(f'benchmark failed: {scenario}/{method}; evidence retained in {job_dir}')
                metrics = json.loads((job_dir / 'metrics.json').read_text(encoding='utf-8'))
                if metrics['status'] != 'PASSED':
                    raise SystemExit(f'benchmark acceptance failed: {job_dir}')
                rows.append(dict(metrics, scenario=scenario, method_order='+'.join(order),
                                 durability_mode='D1',
                                 correctness_run_id=coverage_path.parent.name, raw_evidence=str(job_dir)))

    fields = ['scenario', 'input_sha256', 'event_sequence_sha256', 'config_sha256', 'semantics_sha256',
              'implementation_sha256', 'coverage_manifest_sha256', 'correctness_run_id', 'method',
              'engine_version', 'durability_mode', 'warmup', 'repeat', 'method_order', 'read_every',
              'events', 'reads', 'expected_reads', 'last_read_arrival', 'output_bytes',
              'output_bytes_total', 'setup_ms', 'stream_e2e_ms', 'update_p50_ms', 'update_p95_ms',
              'update_p99_ms', 'read_p50_ms', 'read_p95_ms', 'read_p99_ms', 'update_total_ms',
              'read_total_ms', 'stream_unallocated_ms', 'shutdown_ms', 'recovery_ms',
              'recovery_shutdown_ms', 'lifecycle_total_ms', 'scheduled_output_ok', 'final_oracle_ok', 'recovery_output_ok',
              'client_peak_rss_bytes', 'pipeline_peak_rss_bytes', 'manager_peak_rss_bytes',
              'postgres_peak_rss_bytes', 'pipeline_workers', 'manager_http_workers',
              'pipeline_binary_sha256', 'compilation_profile', 'derived_storage_allocated_bytes',
              'completion_poll_seconds', 'completion_queries', 'completion_sleeps',
              'completion_sleep_ms', 'completion_wait_ms',
              'os_peak_working_set_bytes', 'db_bytes_wal_included',
              'db_bytes_closed', 'status', 'raw_evidence']
    with (run / 'bench.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)

    summary = {}
    for scenario in scenarios:
        for method in methods:
            selected = [row for row in rows if row['scenario'] == scenario and row['method'] == method
                        and row['warmup'] == 0]
            summary[f'{scenario}/{method}'] = {
                'repetitions': len(selected),
                'stream_e2e_ms_median': statistics.median(row['stream_e2e_ms'] for row in selected),
                'update_p50_ms_median': statistics.median(row['update_p50_ms'] for row in selected),
                'read_p50_ms_median': statistics.median(row['read_p50_ms'] for row in selected),
                'recovery_ms_median': statistics.median(row['recovery_ms'] for row in selected),
                'client_peak_rss_bytes_median': statistics.median(row['client_peak_rss_bytes'] for row in selected),
                'pipeline_peak_rss_bytes_median': statistics.median(row['pipeline_peak_rss_bytes'] for row in selected)
                    if method == B2_METHOD else None,
            }
    write_json(run / 'summary.json', summary)
    write_json(run / 'closure_check.json', [
        {'scenario': row['scenario'], 'method': row['method'], 'repeat': row['repeat'],
         'warmup': row['warmup'], 'stream_e2e_ms': row['stream_e2e_ms'],
         'update_total_ms': row['update_total_ms'], 'read_total_ms': row['read_total_ms'],
         'stream_unallocated_ms': row['stream_unallocated_ms']} for row in rows])
    write_json(run / 'run_manifest.json', {
        'status': 'PASSED', 'exit_code': 0, 'protocol': 'BENCH_PROTOCOL_V2',
        'protocol_sha256': sha256_bytes((ROOT / 'experiments' / 'BENCH_PROTOCOL_V2.md').read_bytes()),
        'runner_sha256': sha256_bytes(pathlib.Path(__file__).read_bytes()),
        'child_sha256': sha256_bytes((ROOT / 'experiments' / 'bench_child_v2.py').read_bytes()),
        'workload_manifest_sha256': coverage['workload_manifest_sha256'],
        'coverage_manifest': str(coverage_path),
        'coverage_manifest_sha256': sha256_bytes(coverage_path.read_bytes()),
        'semantics_sha256': coverage['semantics_sha256'],
        'implementation_sha256': coverage['implementation_sha256'],
        'command': [sys.executable, *sys.argv], 'repeats': args.repeats, 'warmups': args.warmups,
        'methods': methods, 'scenarios': scenarios, 'b2': 'EXECUTED' if args.with_b2 else 'PENDING',
        'runtime_binding_sha256': binding_sha if binding else None,
        'runtime_binding': binding,
        'linux_regression_sha256': file_hash(args.linux_regression) if binding else None,
        'rss_component_note': 'distinct sampled RSS peaks; shared pages can be counted in multiple processes',
        'python': sys.version.split()[0], 'jobs': jobs,
        'completed_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    })
    print(json.dumps({'run': str(run), 'rows': len(rows), 'scenarios': len(scenarios),
                      'status': 'PASSED', 'b2': 'EXECUTED' if args.with_b2 else 'PENDING'}, indent=2))


if __name__ == '__main__':
    main()

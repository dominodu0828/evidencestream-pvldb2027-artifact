"""Negative + positive gate tests for the coverage v2 mandatory hash chain.

Per 06_补项轮复核与生成器修正_20261121.md: on INDEPENDENT temp copies,
  case 1: tamper one byte of an oracle JSONL      -> child must refuse
  case 2: delete a required hash field            -> child must refuse
  case 3: wrong byte-count field                  -> child must refuse
  case 0 (positive control): untouched copy       -> modified child runs clean

Original coverage evidence is never modified. The positive control doubles as
the post-fix toolchain smoke run.
"""
import json, pathlib, shutil, subprocess, sys, tempfile, datetime

ROOT = pathlib.Path(__file__).resolve().parents[1]
COV_RUN = pathlib.Path(json.loads((ROOT / 'results' / 'latest_correctness.json')
                                   .read_text())['run']) if False else None
# use the newest v2 coverage run explicitly (not guessed at runtime by callers later)
SCENARIO = 'mixed_f4'
METHOD = 'C_delta'

import glob
cov_runs = sorted(glob.glob(str(ROOT / 'runs' / 'frozen_correctness_*')))
for r in reversed(cov_runs):
    m = json.loads(pathlib.Path(r, 'coverage_manifest.json').read_text(encoding='utf-8'))
    if (m.get('manifest_version') == 2 and m.get('status') == 'PASSED'
            and SCENARIO in m.get('scenarios', {})):
        COV_RUN = pathlib.Path(r)
        break
assert COV_RUN is not None, 'no v2 coverage run found'
WORKLOAD_MANIFEST = pathlib.Path(ROOT / 'experiments' / 'bench_workloads_v1' / 'manifest.json')
RUN = ROOT / 'runs' / ('gate_negatives_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)


def make_copy(tag):
    tmp = RUN / tag
    tmp.mkdir()
    cov_copy = tmp / 'coverage_manifest.json'
    shutil.copy(COV_RUN / 'coverage_manifest.json', cov_copy)
    shutil.copytree(COV_RUN / 'outputs', tmp / 'outputs')
    return tmp, cov_copy


def run_child(cov_copy, workdir, db_name):
    db = workdir / db_name
    out = workdir / (db_name + '.metrics.json')
    wl = json.loads(WORKLOAD_MANIFEST.read_text(encoding='utf-8'))
    workload_path = WORKLOAD_MANIFEST.parent / f'{SCENARIO}.json'
    # child hashes the workload bytes itself; copy not needed, point at frozen file
    r = subprocess.run(
        [sys.executable, '-B', '-X', 'utf8', str(ROOT / 'experiments' / 'bench_child_v2.py'),
         str(workload_path), METHOD, '0', '-1', '1', str(db), str(out), str(cov_copy)],
        capture_output=True, text=True, timeout=300)
    return r


results = []
# case 0: positive control on untouched copy
tmp0, cov0 = make_copy('case0_positive_control')
r0 = run_child(cov0, tmp0, 'state.sqlite')
results.append({'case': 'positive_control', 'exit_code': r0.returncode,
                'passed': r0.returncode == 0,
                'note': 'modified child runs clean on a v2 coverage copy (toolchain smoke)'})
(tmp0 / 'stderr.log').write_text(r0.stderr, encoding='utf-8')
(tmp0 / 'stdout.log').write_text(r0.stdout, encoding='utf-8')

# case 1: tamper one byte inside an oracle JSONL (append a newline)
tmp1, cov1 = make_copy('case1_tampered_oracle')
oracle = tmp1 / 'outputs' / SCENARIO / 'B0_full_sql.jsonl'
data = oracle.read_bytes()
oracle.write_bytes(data + b'\n')  # alters content and size
r1 = run_child(cov1, tmp1, 'state.sqlite')
ok1 = r1.returncode != 0 and 'oracle evidence' in (r1.stderr + r1.stdout)
results.append({'case': 'tampered_oracle_file', 'exit_code': r1.returncode, 'passed': ok1,
                'stderr_head': r1.stderr[-300:]})
(tmp1 / 'stderr.log').write_text(r1.stderr, encoding='utf-8')

# case 2: delete a required hash field from the manifest
tmp2, cov2 = make_copy('case2_missing_hash_field')
m2 = json.loads(cov2.read_text(encoding='utf-8'))
del m2['scenarios'][SCENARIO]['methods'][METHOD]['oracle_evidence_sha256']
cov2.write_text(json.dumps(m2, indent=2), encoding='utf-8')
r2 = run_child(cov2, tmp2, 'state.sqlite')
ok2 = r2.returncode != 0 and 'missing required field' in (r2.stderr + r2.stdout)
results.append({'case': 'missing_hash_field', 'exit_code': r2.returncode, 'passed': ok2,
                'stderr_head': r2.stderr[-300:]})
(tmp2 / 'stderr.log').write_text(r2.stderr, encoding='utf-8')

# case 3: wrong byte-count field
tmp3, cov3 = make_copy('case3_wrong_byte_count')
m3 = json.loads(cov3.read_text(encoding='utf-8'))
m3['scenarios'][SCENARIO]['methods'][METHOD]['oracle_evidence_bytes'] = \
    m3['scenarios'][SCENARIO]['methods'][METHOD]['oracle_evidence_bytes'] + 1
cov3.write_text(json.dumps(m3, indent=2), encoding='utf-8')
r3 = run_child(cov3, tmp3, 'state.sqlite')
ok3 = r3.returncode != 0 and 'byte count' in (r3.stderr + r3.stdout)
results.append({'case': 'wrong_byte_count', 'exit_code': r3.returncode, 'passed': ok3,
                'stderr_head': r3.stderr[-300:]})
(tmp3 / 'stderr.log').write_text(r3.stderr, encoding='utf-8')

all_ok = all(x['passed'] for x in results)
(RUN / 'results.json').write_text(json.dumps({
    'coverage_run': str(COV_RUN), 'scenario': SCENARIO, 'method': METHOD,
    'all_passed': all_ok, 'cases': results}, indent=2), encoding='utf-8')
print(json.dumps({'run': str(RUN), 'all_passed': all_ok,
                  'cases': {x['case']: x['passed'] for x in results}}))
sys.exit(0 if all_ok else 1)

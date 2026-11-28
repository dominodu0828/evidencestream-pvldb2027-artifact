"""A0 takeover audit: verify every hash and manifest referenced by the handover plan.

Writes runs/a0_takeover_<ts>/ with a single takeover_manifest.json and does not
modify any existing asset. Exit code 0 only if all referenced hashes match.
"""
import hashlib, json, pathlib, platform, datetime, sqlite3, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUN = ROOT / 'runs' / ('a0_takeover_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)
report = {'run_dir': str(RUN), 'checks': []}
failures = 0

def check(label, expect, actual, evidence):
    global failures
    ok = expect == actual
    if not ok:
        failures += 1
    report['checks'].append({'item': label, 'expected': expect, 'actual': actual,
                             'match': ok, 'evidence': evidence})
    return ok

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

# 1. Semantics V1 hash stated in the handover plan.
plan_expect = '3a7883589bb2e80e3c746789950e77fc62ca8e16b885dcefd14e3e55ae4b92db'
check('SEMANTICS_V1.md sha256', plan_expect, sha(ROOT / 'SEMANTICS_V1.md'), '02_ZCode_GateAB_详细技术方案.md §2')

# 2. Source hashes against the latest correctness run manifest.
corr = ROOT / 'runs' / 'gate_ab_correctness_20261118_032528_647622'
cm = json.loads((corr / 'run_manifest.json').read_text(encoding='utf-8'))
check('correctness run checks', 12327, cm['checks'], corr.name + '/run_manifest.json')
check('correctness run mismatches', 0, cm['mismatches'], corr.name + '/run_manifest.json')
check('correctness run exit_code', 0, cm['exit_code'], corr.name + '/run_manifest.json')
check('semantics hash in run', plan_expect, cm['semantics_sha256'], corr.name + '/run_manifest.json')
for rel, expect in cm['sources'].items():
    check('source ' + rel, expect, sha(ROOT / rel), corr.name + '/run_manifest.json')

# 3. P0 reference: 8 members against the migration manifest.
mig = json.loads((ROOT / 'sources' / 'MIGRATION_MANIFEST.json').read_text(encoding='utf-8'))
for m in mig['members']:
    lp = pathlib.Path(m['local_path'])
    check('p0 ' + m['zip_member'], m['sha256'], sha(lp) if lp.exists() else 'MISSING',
          'sources/MIGRATION_MANIFEST.json')

# 4. Frozen HLS data against its manifest.
dmdir = ROOT / 'data' / 'hls_l30_20261118_032407_253515'
dm = json.loads((dmdir / 'data_manifest.json').read_text(encoding='utf-8'))
for rel, meta in dm['files'].items():
    check('data ' + rel, meta['sha256'], sha(dmdir / rel) if (dmdir / rel).exists() else 'MISSING',
          'data/hls_l30_20261118_032407_253515/data_manifest.json')

# 5. Environment fingerprint.
py = sys.executable
import sqlite3 as s3
report['environment'] = {
    'python': sys.version,
    'python_executable': py,
    'sqlite': s3.sqlite_version,
    'platform': platform.platform(),
    'machine': platform.machine(),
}
# Rasterio/GDAL from the isolated .deps tree (informational only).
try:
    sys.path.insert(0, str(ROOT / '.deps'))
    import rasterio
    report['environment']['rasterio'] = rasterio.__version__
    report['environment']['gdal'] = rasterio.__gdal_version__
except Exception as ex:
    report['environment']['rasterio'] = 'unavailable: ' + repr(ex)

# 6. Engine availability probe (bounded, no installs).
def probe(cmd):
    import subprocess
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return {'command': cmd, 'exit_code': r.returncode,
                'stdout_head': (r.stdout or '')[:200], 'stderr_head': (r.stderr or '')[:200]}
    except FileNotFoundError:
        return {'command': cmd, 'exit_code': None, 'note': 'executable not found'}
report['b2_availability'] = [
    probe(['docker', 'version']),
    probe(['wsl', '--status']),
    probe(['podman', '--version']),
]
# Local Feldera HTTP endpoint probe (localhost only, bounded).
try:
    import urllib.request
    urllib.request.urlopen('http://127.0.0.1:8080/v0/config', timeout=3)
    report['b2_availability'].append({'feldera_local': 'responding'})
except Exception as ex:
    report['b2_availability'].append({'feldera_local_8080': 'not available',
                                      'detail': type(ex).__name__ + ': ' + str(ex)[:120]})

report['verdict'] = ('ALL_HASHES_MATCH' if failures == 0 else str(failures) + ' HASH MISMATCHES')
report['b2_verdict'] = ('UNAVAILABLE_ON_THIS_HOST' if all(
    p.get('exit_code') not in (0,) for p in report['b2_availability'] if 'command' in p)
    else 'SEE_PROBES')
report['exit_code'] = 1 if failures else 0
(RUN / 'takeover_manifest.json').write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'run': str(RUN), 'checks': len(report['checks']), 'failures': failures,
                  'verdict': report['verdict'], 'b2_verdict': report['b2_verdict']}))
sys.exit(report['exit_code'])

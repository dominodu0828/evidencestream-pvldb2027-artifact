"""Snapshot research inputs for cloud transfer; never rewrite frozen evidence."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import zipfile

ROOT = Path(__file__).resolve().parents[1]
STAMP = datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f')
DEST = ROOT / 'runs' / ('codex_cloud_handoff_' + STAMP)
DEST.mkdir(parents=True, exist_ok=False)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def pack(name, paths):
    files = set()
    for p in paths:
        if not p.exists():
            raise FileNotFoundError(p)
        files.update([p] if p.is_file() else (q for q in p.rglob('*') if q.is_file()))
    files = sorted(p for p in files if '__pycache__' not in p.parts and p.suffix != '.pyc')
    entries = []
    archive = DEST / (name + '.zip')
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in files:
            if p.is_symlink() or not p.resolve().is_relative_to(ROOT.resolve()):
                raise ValueError('Unexpected source path: ' + str(p))
            data = p.read_bytes()
            rel = p.relative_to(ROOT).as_posix()
            entries.append({'path': rel, 'bytes': len(data), 'sha256': digest(data)})
            z.writestr(rel, data)
        manifest = {'format': 1, 'created_utc': datetime.now(timezone.utc).isoformat(),
                    'purpose': name, 'source_root': str(ROOT), 'files': entries,
                    'notes': ['Historical Windows paths and evidence are preserved verbatim.',
                              'Regenerate cloud coverage and timings; never rewrite historical manifests.',
                              'Package verification is not B2 acceptance.']}
        z.writestr('CLOUD_TRANSFER_MANIFEST.json', json.dumps(manifest, ensure_ascii=False, indent=2))
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        for row in entries:
            data = z.read(row['path'])
            assert len(data) == row['bytes'] and digest(data) == row['sha256']
    for row in entries:
        assert digest((ROOT / row['path']).read_bytes()) == row['sha256'], 'Source changed during snapshot'
    return {'archive': str(archive), 'sha256': digest(archive.read_bytes()),
            'bytes': archive.stat().st_size, 'files': len(entries),
            'source_bytes': sum(row['bytes'] for row in entries), 'verified': True}

core = [ROOT / name for name in ('src', 'tests', 'experiments', 'scripts', 'data', 'p0_reference')]
core += list(ROOT.glob('*.md')) + [ROOT / 'data_manifest.json']
evidence_names = [
    'gate_ab_correctness_20261119_041722_322085',
    'frozen_correctness_20261120_030517_115530',
    'bench_matrix_v2_20261120_030702_762376',
    'frozen_correctness_20261121_233831_283991',
    'bench_matrix_v2_20261122_002857_227960',
    'gate_negatives_20261121_233823_622553',
    'classification_fix1_v2_20261122_005017_270456',
    'generator_fix1_review_20261122_002732_469739',
    'b2_fixture_20261122_210045_925940',
    'qa_bit_verify_20261121',
]
result = {'status': 'PACKAGED_NOT_TRANSFERRED',
          'cloud_thread_id': '6b0451c0-efac-83ec-be67-47117900309d',
          'gate_b': 'HOLD', 'archives': [pack('EvidenceStream_cloud_core', core),
          pack('EvidenceStream_historical_evidence', [ROOT / 'runs' / n for n in evidence_names])]}
(DEST / 'run_manifest.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'run_dir': str(DEST), **result}, ensure_ascii=False, indent=2))

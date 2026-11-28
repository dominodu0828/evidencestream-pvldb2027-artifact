"""Build data manifest v2 as a NEW file (supplement/V2 instruction §5).

Fixes the v1 defect where source_files.*.sha256 contained file PATHS instead of
hashes; re-validates every file entry (64-hex schema + actual bytes); embeds the
officially verified QA bit table (64 = LOW aerosol correction); records UTC and
+08:00 timestamps with an honest assessment of what the mtime evidence can and
cannot prove. The v1 manifest file is preserved untouched in the same directory;
only the top-level pointer is updated.
"""
import csv, datetime, hashlib, json, pathlib, re

ROOT = pathlib.Path(__file__).resolve().parents[1]
SL = ROOT / 'data' / 'hls_l30_slices_20261118_033833_832361'
V1 = json.loads((SL / 'data_manifest.json').read_text(encoding='utf-8'))

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def ts(p):
    st = pathlib.Path(p).stat()
    utc = datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone.utc)
    return {'mtime_utc': utc.isoformat(),
            'mtime_plus0800': utc.astimezone(datetime.timezone(datetime.timedelta(hours=8))).isoformat()}

failures = []

# 1. per-file validation of every entry recorded in v1
file_validation = {}
for rel, meta in V1['files'].items():
    p = SL / rel
    if not p.exists():
        failures.append({'file': rel, 'problem': 'missing'})
        continue
    recorded = meta['sha256']
    if not (isinstance(recorded, str) and re.fullmatch(r'[0-9a-f]{64}', recorded)):
        failures.append({'file': rel, 'problem': 'recorded sha256 is not 64-hex'})
    actual = sha(p)
    file_validation[rel] = {'recorded_sha256': recorded, 'actual_sha256': actual,
                            'hex_schema_ok': bool(re.fullmatch(r'[0-9a-f]{64}', recorded)),
                            'bytes_match': actual == recorded,
                            'bytes': p.stat().st_size}
    if actual != recorded:
        failures.append({'file': rel, 'problem': 'hash mismatch'})

# 2. fix source_files with real hashes
src_dir = ROOT / 'data' / 'hls_l30_20261118_032407_253515'
source_files = {
    'B04': {'path': str(src_dir / 'B04.source.tif'),
            'sha256': sha(src_dir / 'B04.source.tif'),
            'bytes': (src_dir / 'B04.source.tif').stat().st_size},
    'Fmask': {'path': str(src_dir / 'Fmask.source.tif'),
              'sha256': sha(src_dir / 'Fmask.source.tif'),
              'bytes': (src_dir / 'Fmask.source.tif').stat().st_size},
}
v1_defect = {k: {'recorded_sha256_field_contains': V1['source_files'][k]['sha256']}
             for k in source_files}

# 3. recompute the summary from pixels.csv to confirm v1 summary honesty
rows = list(csv.DictReader((SL / 'pixels.csv').open(encoding='utf-8')))
summary = {}
for p_, r, c, cat in [(0, 512, 512, 'C1_qa_excluded'), (1, 1536, 1024, 'C1_qa_excluded'),
                      (2, 0, 0, 'C2_high_accept'), (3, 0, 32, 'C3_mixed'),
                      (4, 0, 2333, 'C4_nodata_edge')]:
    sub = [x for x in rows if int(x['patch']) == p_]
    summary[str(p_)] = {'pixels': len(sub), 'present': sum(int(x['present']) for x in sub),
                        'accepted': sum(int(x['accepted']) for x in sub),
                        'category': cat, 'row': r, 'col': c}
summary_match = all(summary[k] == V1['summary'][k] for k in summary)

# 4. timestamps with honest sequence assessment
timeline = {
    'SLICE_SELECTION_V1.json': ts(ROOT / 'data' / 'SLICE_SELECTION_V1.json'),
    'pixels.csv (scan output)': ts(SL / 'pixels.csv'),
    'data_manifest_v1.json': ts(SL / 'data_manifest.json'),
    'select_slices.py (current)': ts(ROOT / 'scripts' / 'select_slices.py'),
}
sequence_assessment = (
    'Protocol file mtime (2026-11-18T03:35:42+08:00) precedes scan outputs '
    '(pixels.csv 03:38:35+08:00) by ~3 minutes, consistent with the pre-registered '
    '"frozen before scan" claim. However mtimes prove last modification only; file '
    'creation order is not independently verifiable on this filesystem, so the claim '
    'is mtime-supported, not proven. select_slices.py was edited during the '
    '2026-11-19 review round (current mtime 2026-11-19T04:08:28+08:00), so its '
    'current hash is not the generation-time script hash; the generation-time '
    'behavior is evidenced by the retained outputs and their cross-checks instead.'
)

# 5. verified QA bit table (official Table 4 image, downloaded and read 2026-11-21)
qa_bit_table = {
    'evidence_image': 'runs/qa_bit_verify_20261121/Table-4_downloaded.png',
    'evidence_image_sha256': '1a3ba6471db33478bee47c844f3641d63b8532c8414437c64f21a2b3c303d54b',
    'source_url': 'https://hls.gsfc.nasa.gov/wp-content/uploads/2026/04/Table-4.png',
    'transcription': {
        'bit0': 'Cirrus - Reserved, but not used in HLS V2.0 (N/A)',
        'bit1': 'Cloud', 'bit2': 'Adjacent to cloud/shadow', 'bit3': 'Cloud shadow',
        'bit4': 'Snow/ice', 'bit5': 'Water',
        'bits6_7': 'AOT level; two-char notation is (bit6,bit7) per the frozen page text '
                   '"01 means 0 for bit 6 and 1 for bit 7": 00=climatology, 10=low, '
                   '01=medium, 11=high',
    },
    'byte_decoding': {'0': 'climatology, accepted', '64': 'LOW aerosol, accepted',
                      '128': 'medium aerosol, accepted', '192': 'HIGH aerosol, excluded',
                      '255': 'Fmask nodata, excluded'},
    'correction': 'The 2026-11-18 verify_data label "medium_aot_64" was a wrong domain '
                  'label: byte 64 is LOW aerosol. The acceptance behavior (accepted) was '
                  'correct and unchanged. Corrected labels verified in '
                  'runs/data_verify_20261121_073451_633441 (43 checks, 0 failures).',
    'limit': 'Bit-name semantics are now image-verified; the earlier bitwise-vs-divmod '
             'equivalence alone never established domain labels.',
}

manifest_v2 = {
    'manifest_version': 2,
    'supersedes': 'data_manifest.json (v1, preserved untouched in this directory)',
    'purpose': 'Corrects the v1 source_files defect, revalidates all file hashes, embeds '
               'the officially verified QA bit table, and records timestamps honestly.',
    'schema': 'SEMANTICS_V1',
    'item_id': V1['item_id'], 'product': V1['product'], 'doi': V1['doi'],
    'observation_time': V1['observation_time'],
    'slice_selection_protocol': 'data/SLICE_SELECTION_V1.json',
    'license_source_field': V1['license_source_field'],
    'license_researcher_judgment': V1['license_researcher_judgment'],
    'license_url': V1['license_url'],
    'acknowledgement': V1['acknowledgement'],
    'qa_policy': V1['qa_policy'],
    'qa_bit_table': qa_bit_table,
    'value_semantics': V1['value_semantics'],
    'revisions': V1['revisions'],
    'source_files': source_files,
    'v1_source_files_defect': v1_defect,
    'file_validation': file_validation,
    'summary_recomputed_matches_v1': summary_match,
    'summary': summary,
    'windows': V1['windows'],
    'timeline': timeline,
    'sequence_assessment': sequence_assessment,
    'validation_failures': failures,
    'cross_check_reference': 'runs/data_verify_20261121_073451_633441/verify_report.json '
                             '(43 checks: patch0/1 re-extraction identical to frozen rows, '
                             'georeferencing, boundary fixtures, corrected AOT labels)',
    'versions': V1['versions'],
    'generated_by': {'script': 'scripts/build_data_manifest_v2.py',
                     'script_sha256': sha(ROOT / 'scripts' / 'build_data_manifest_v2.py'),
                     'generated_utc': datetime.datetime.now(datetime.timezone.utc).isoformat()},
}

out = SL / 'data_manifest_v2.json'
out.write_text(json.dumps(manifest_v2, ensure_ascii=False, indent=2), encoding='utf-8')

# 6. update the top-level pointer (v2 pointer; prior pointers archived in place)
top_path = ROOT / 'data_manifest.json'
top = json.loads(top_path.read_text(encoding='utf-8'))
top_history = top.get('pointer_history', [])
top_history.append({'manifest_path': top.get('manifest_path'),
                    'pointer_version': top.get('pointer_version'), 'superseded_utc':
                    datetime.datetime.now(datetime.timezone.utc).isoformat()})
top.update({
    'manifest_path': str(out),
    'pointer_version': 3,
    'updated_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'updated_plus0800': datetime.datetime.now(datetime.timezone.utc)
                        .astimezone(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
    'pointer_note': 'Points to data manifest v2 (corrected source_files, verified QA bit '
                    'table). Manifest v1 remains in the slice directory untouched.',
    'pointer_history': top_history,
})
top_path.write_text(json.dumps(top, ensure_ascii=False, indent=2), encoding='utf-8')

print(json.dumps({'written': str(out), 'validation_failures': failures,
                  'summary_match': summary_match, 'files_validated': len(file_validation),
                  'source_files_fixed': {k: v['sha256'][:16] for k, v in source_files.items()}}))

"""A2: execute the pre-registered SLICE_SELECTION_V1 scan and freeze the new slices.

Reads data/SLICE_SELECTION_V1.json (protocol frozen before this script existed),
scans the tile with integral-image window statistics, extracts the selected
windows, writes pixels.csv and a corrected data manifest into a new
data/hls_l30_slices_<ts>/ directory. Existing acquisitions are not modified.
"""
import csv, hashlib, json, pathlib, sys, datetime
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / '.deps'))
import numpy as np
import rasterio

ROOT = pathlib.Path(__file__).resolve().parents[1]
PROTO = json.loads((ROOT / 'data' / 'SLICE_SELECTION_V1.json').read_text(encoding='utf-8'))
OUT = ROOT / 'data' / ('hls_l30_slices_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
OUT.mkdir(parents=True)
OLD = ROOT / 'data' / 'hls_l30_20261118_032407_253515'

b04_path = ROOT / PROTO['source_files']['B04']
fm_path = ROOT / PROTO['source_files']['Fmask']
assert hashlib.sha256(b04_path.read_bytes()).hexdigest() == PROTO['source_files']['B04_sha256']
assert hashlib.sha256(fm_path.read_bytes()).hexdigest() == PROTO['source_files']['Fmask_sha256']

with rasterio.open(b04_path) as ds:
    b04 = ds.read(1)
    b04_prof = ds.profile.copy()
    b04_transform = ds.transform
with rasterio.open(fm_path) as ds:
    fmask = ds.read(1)
    fm_prof = ds.profile.copy()
    fm_transform = ds.transform
assert b04.shape == fmask.shape == tuple(PROTO['source_files']['tile_shape'])

present = (b04 != -9999)
accepted = (fmask != 255) & ((fmask & 30) == 0) & ((fmask & 192) != 192)

def integral(mask):
    a = mask.astype(np.int32)
    ii = np.zeros((a.shape[0] + 1, a.shape[1] + 1), dtype=np.int64)
    ii[1:, 1:] = a.cumsum(0).cumsum(1)
    return ii

ii_p, ii_a = integral(present), integral(accepted)

def window_stats(row, col, h=16, w=16):
    p = ii_p[row + h, col + w] - ii_p[row, col + w] - ii_p[row + h, col] + ii_p[row, col]
    a = ii_a[row + h, col + w] - ii_a[row, col + w] - ii_a[row + h, col] + ii_a[row, col]
    return p / 256, a / 256

H, W = b04.shape
selected, scan_log = {}, []

def parse_bounds(spec):
    lo, hi = 0.0, 1.1
    if '>=' in spec: lo = float(spec.split('>= ')[1].split(' AND')[0])
    if '<=' in spec: hi = float(spec.split('<= ')[1])
    return lo, hi

def scan(cat):
    cond = cat['inner_conditions']
    p_lo, p_hi = parse_bounds(cond.get('present_ratio', '>= 0.0'))
    a_lo, a_hi = parse_bounds(cond.get('accepted_ratio', '>= 0.0'))
    found = None
    for row in range(0, H - 32 + 1):
        for col in range(0, W - 32 + 1):
            pr, ar = window_stats(row, col)
            if pr >= p_lo and pr <= p_hi and ar >= a_lo and ar <= a_hi:
                found = (row, col, pr, ar)
                break
        if found:
            break
    scan_log.append({'category': cat['id'], 'result': ('FOUND' if found else 'NOT_FOUND'),
                     'window': None if not found else {'row': found[0], 'col': found[1],
                                                      'present_ratio': found[2], 'accepted_ratio': found[3]}})
    return found

for cat in PROTO['categories'][1:]:
    f = scan(cat)
    if f:
        selected[cat['id']] = f

if len(selected) != 3:
    (OUT / 'scan_result.json').write_text(json.dumps(
        {'scan_log': scan_log, 'selected': {k: list(v) for k, v in selected.items()}},
        indent=2), encoding='utf-8')
    print(json.dumps({'status': 'INCOMPLETE', 'scan_log': scan_log}))
    sys.exit(1)

# Extract outer 32x32 windows: the two existing QA-excluded windows plus the three new ones.
extracts = [
    (0, 512, 512, 'C1_qa_excluded'),
    (1, 1536, 1024, 'C1_qa_excluded'),
    (2, selected['C2_high_accept'][0], selected['C2_high_accept'][1], 'C2_high_accept'),
    (3, selected['C3_mixed'][0], selected['C3_mixed'][1], 'C3_mixed'),
    (4, selected['C4_nodata_edge'][0], selected['C4_nodata_edge'][1], 'C4_nodata_edge'),
]
rows_csv = []
file_hashes = {}
def reg(name):
    p = OUT / name
    file_hashes[name] = {'bytes': p.stat().st_size, 'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
from rasterio.windows import Window
from rasterio.windows import transform as window_transform
for patch, row, col, cat in extracts:
    win = Window(col, row, 32, 32)
    for prof, arr, tag in [(b04_prof, b04, 'B04'), (fm_prof, fmask, 'Fmask')]:
        p = prof.copy()
        p.update(height=32, width=32, transform=window_transform(win, prof['transform']))
        out_name = f'patch{patch}_{tag}.tif'
        with rasterio.open(OUT / out_name, 'w', **p) as dst:
            dst.write(arr[row:row + 32, col:col + 32], 1)
        reg(out_name)
    sub_b = b04[row:row + 32, col:col + 32]
    sub_f = fmask[row:row + 32, col:col + 32]
    pres = (sub_b != -9999).astype(int)
    acc = ((sub_f != 255) & ((sub_f & 30) == 0) & ((sub_f & 192) != 192)).astype(int)
    for dr in range(32):
        for dc in range(32):
            cell = patch * 1024 + dr * 32 + dc  # frozen global cell-ID convention: patch p occupies [p*1024, (p+1)*1024)
            rows_csv.append({'patch': patch, 'row': row + dr, 'col': col + dc, 'cell': cell,
                             'bucket': 0, 'red_dn': int(sub_b[dr, dc]), 'fmask': int(sub_f[dr, dc]),
                             'present': int(pres[dr, dc]), 'accepted': int(acc[dr, dc])})

with (OUT / 'pixels.csv').open('w', newline='', encoding='utf-8') as f:
    wcsv = csv.DictWriter(f, fieldnames=['patch', 'row', 'col', 'cell', 'bucket', 'red_dn',
                                         'fmask', 'present', 'accepted'])
    wcsv.writeheader()
    wcsv.writerows(rows_csv)
reg('pixels.csv')

# Independent cross-check: patches 0/1 must reproduce the old frozen pixels.csv rows exactly.
old_rows = list(csv.DictReader((OLD / 'pixels.csv').open(encoding='utf-8')))
mismatch = 0
for r in rows_csv:
    if r['patch'] in (0, 1):
        o = [x for x in old_rows if int(x['patch']) == r['patch'] and int(x['cell']) == r['cell']]
        if not o or any(int(o[0][k]) != r[k] for k in ['row', 'col', 'cell', 'red_dn', 'fmask', 'present', 'accepted']):
            mismatch += 1
assert mismatch == 0, f'{mismatch} rows differ from frozen pixels.csv'

summary = {}
for patch, *_ in extracts:
    sub = [r for r in rows_csv if r['patch'] == patch]
    summary[str(patch)] = {'pixels': len(sub), 'present': sum(r['present'] for r in sub),
                           'accepted': sum(r['accepted'] for r in sub),
                           'category': extracts[patch][3],
                           'row': extracts[patch][1], 'col': extracts[patch][2]}

manifest = {
    'manifest_path': str(OUT / 'data_manifest.json'),
    'status': 'ACQUIRED',
    'schema': 'SEMANTICS_V1',
    'slice_selection_protocol': 'data/SLICE_SELECTION_V1.json',
    'item_id': 'HLS.L30.T15TWE.2024179T165305.v2.0',
    'product': 'HLSL30.002',
    'doi': '10.5067/HLS/HLSL30.002',
    'acquired_utc': '2026-11-18 (slices re-extracted from frozen originals)',
    'observation_time': '2024-06-27T16:53:05.766320Z',
    'license_source_field': {
        'stac_collection_license_verbatim': 'proprietary',
        'stac_license_link': 'https://lpdaac.usgs.gov/data/data-citation-and-policies/',
        'item_license': None,
        'note': 'The STAC collection license field literally says "proprietary" and links the LP DAAC Data Citation and Policies page. This is recorded verbatim as a source field; the researcher judgment below is kept separate and is not a replacement for it.'
    },
    'license_researcher_judgment': 'Per the USGS EROS data use policy (frozen copy: license_usgs.pdf in the prior acquisition directory; public page https://www.usgs.gov/centers/eros/science/usgs-eros-archive-data-use-and-citation), NASA HLS data distributed through LP DAAC may be used and cited unless expressly restricted; no additional restriction was identified for this product. No CC license is asserted, and the source "proprietary" field is not overridden. A web request to the policy page returned HTTP 405 during the prior acquisition, so the frozen PDF is the primary evidence.',
    'license_url': 'https://www.usgs.gov/centers/eros/science/usgs-eros-archive-data-use-and-citation',
    'acknowledgement': 'Data distributed by NASA LP DAAC at USGS EROS; original acquisition via Microsoft Planetary Computer; slices re-extracted locally from hash-verified frozen originals.',
    'qa_policy': PROTO['qa_policy']['accepted'] + '; ' + PROTO['qa_policy']['note'],
    'qa_bit_evidence': 'Frozen HLS product page (hls_products.html): QA layer is an 8-bit bit-packed Fmask integer; bits 6-7 form the AOT level unit; QA bits are not mutually exclusive. The per-bit name table (Table 4) is embedded as an image in that page; the frozen acceptance mask (bits 1-4 zero, AOT not high) is consistent with the HLS v2.0 layout and is independently re-verified bit-arithmetic-wise by scripts/verify_data.py.',
    'value_semantics': 'Exact B04 stored integer DN sum; scale 0.0001, no physical interpretation of spatial sum claimed.',
    'revisions': 'No real revisions acquired or claimed. All ordering/lateness/retraction/correction/move/QA-flip events in experiments are synthetic (real spatial/QA substrate + synthetic revisions).',
    'prior_manifest_preserved': str(OLD / 'data_manifest.json'),
    'prior_manifest_correction': 'The prior manifest\'s license_interpretation called the STAC "proprietary" field a "link placeholder", which overstates the evidence. This manifest separates the verbatim source field, the official policy links, and researcher judgment instead.',
    'source_files': {k: {'sha256': PROTO['source_files'][k + '_sha256'], 'path': str(ROOT / PROTO['source_files'][k])}
                     for k in ['B04', 'Fmask']},
    'windows': [
        {'patch': p, 'row': r, 'col': c, 'height': 32, 'width': 32, 'crs': 'EPSG:32615',
         'category': cat, 'red_nodata': -9999.0, 'qa_nodata': 255.0}
        for p, r, c, cat in extracts
    ],
    'rows': len(rows_csv),
    'summary': summary,
    'versions': {'python': sys.version.split()[0], 'rasterio': rasterio.__version__,
                 'numpy': np.__version__, 'gdal': rasterio.__gdal_version__},
    'files': file_hashes,
    'scan_log': scan_log,
    'command': [sys.executable, str(pathlib.Path(__file__))],
}
(OUT / 'data_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                        encoding='utf-8')
print(json.dumps({'out': str(OUT), 'patches': summary, 'crosscheck_patch01': 'IDENTICAL_TO_FROZEN'}))

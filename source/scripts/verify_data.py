"""A2 independent data QA (plan §5.3).

Re-derives every frozen slice from the hash-verified source rasters and checks:
  1. source and slice file hashes;
  2. bit-arithmetic (div/mod) decode of the QA policy vs the production bitmask
     implementation, over all 256 possible QA bytes plus the actual slice bytes;
  3. boundary fixtures: DN=0 valid, B04 nodata, Fmask nodata 255, Fmask 0,
     high-aerosol bytes, water-only bytes;
  4. per-pixel agreement between pixels.csv and a fresh rasterio re-extraction;
  5. CRS / transform / size consistency of the 32x32 window files;
  6. inner 16x16 executed-window statistics.

Writes runs/data_verify_<ts>/verify_report.json; exit code 0 iff all checks pass.
"""
import csv, hashlib, json, pathlib, sys, datetime
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / '.deps'))
import numpy as np
import rasterio

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUN = ROOT / 'runs' / ('data_verify_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)
R = {'checks': [], 'failures': 0}

def check(label, ok, detail=None):
    R['failures'] += 0 if ok else 1
    R['checks'].append({'item': label, 'pass': bool(ok), **({'detail': detail} if detail else {})})

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

manifest = json.loads((ROOT / 'data_manifest.json').read_text(encoding='utf-8'))
mdir = pathlib.Path(manifest['manifest_path']).parent
dm = json.loads(mdir.joinpath('data_manifest.json').read_text(encoding='utf-8'))
sel = json.loads((ROOT / 'data' / 'SLICE_SELECTION_V1.json').read_text(encoding='utf-8'))

# 1. hashes
check('slice_selection_protocol_frozen', sel['protocol'] == 'SLICE_SELECTION_V1')
src = ROOT / 'data' / 'hls_l30_20261118_032407_253515'
check('B04 source hash', sha(src / 'B04.source.tif') == sel['source_files']['B04_sha256'])
check('Fmask source hash', sha(src / 'Fmask.source.tif') == sel['source_files']['Fmask_sha256'])
for rel, meta in dm['files'].items():
    check('slice file ' + rel, sha(mdir / rel) == meta['sha256'])

# 2. bit arithmetic decode vs bitmask over all 256 bytes
def accepted_bitmask(b):
    return int(b != 255 and (b & 30) == 0 and (b & 192) != 192)

def accepted_divmod(b):
    if b == 255: return 0
    bits = [(b // (1 << i)) % 2 for i in range(8)]  # div/mod decode, bit 0..7
    cloud, adj, shadow, snow = bits[1], bits[2], bits[3], bits[4]
    aot_high = bits[6] == 1 and bits[7] == 1
    return int(not (cloud or adj or shadow or snow or aot_high))

table = {b: {'bitmask': accepted_bitmask(b), 'divmod': accepted_divmod(b),
             'bits': [(b // (1 << i)) % 2 for i in range(8)]} for b in range(256)}
mism = [b for b, v in table.items() if v['bitmask'] != v['divmod']]
check('bit_decode_vs_bitmask_all_256', not mism, {'mismatches': mism})
# spot semantics: water-only (bit5=32) accepted; each excluded flag rejected
check('water_only_accepted', accepted_bitmask(32) == 1)
check('cloud_bit1_rejected', accepted_bitmask(2) == 0)
check('adjacent_bit2_rejected', accepted_bitmask(4) == 0)
check('shadow_bit3_rejected', accepted_bitmask(8) == 0)
check('snow_bit4_rejected', accepted_bitmask(16) == 0)
check('high_aot_192_rejected', accepted_bitmask(192) == 0)
# Official HLS v2.0 Table 4 (runs/qa_bit_verify_20261121/Table-4_downloaded.png, transcribed):
# bits 6-7 notation is (bit6,bit7) per the frozen page text "01 means 0 for bit 6 and
# 1 for bit 7"; 00=climatology, 10=low, 01=medium, 11=high. Hence 64=(1,0)=LOW,
# 128=(0,1)=MEDIUM, 192=(1,1)=HIGH (excluded), 0=climatology (accepted).
check('low_aot_64_accepted', accepted_bitmask(64) == 1)
check('medium_aot_128_accepted', accepted_bitmask(128) == 1)
check('climatology_aot_0_accepted', accepted_bitmask(0) == 1)
check('qa_byte0_accepted', accepted_bitmask(0) == 1)
check('qa_nodata255_rejected', accepted_bitmask(255) == 0)
R['qa_decode_table'] = {str(b): v['bitmask'] for b, v in table.items()}

with rasterio.open(src / 'B04.source.tif') as ds:
    b04 = ds.read(1); t_src = ds.transform; crs_src = str(ds.crs)
with rasterio.open(src / 'Fmask.source.tif') as ds:
    fmask = ds.read(1)

def pred(arr_b, arr_f):
    return (arr_b != -9999), ((arr_f != 255) & ((arr_f & 30) == 0) & ((arr_f & 192) != 192))

# 3+4. per-pixel re-extraction agreement
rows = list(csv.DictReader(mdir.joinpath('pixels.csv').open(encoding='utf-8')))
by_patch = {}
for r in rows: by_patch.setdefault(int(r['patch']), []).append(r)
win_meta = {w['patch']: w for w in dm['windows']}
for p, rs in sorted(by_patch.items()):
    w = win_meta[p]
    r0, c0 = w['row'], w['col']
    b = b04[r0:r0 + 32, c0:c0 + 32]; f = fmask[r0:r0 + 32, c0:c0 + 32]
    pres, acc = pred(b, f)
    bad = 0
    for r in rs:
        dr, dc = int(r['row']) - r0, int(r['col']) - c0
        if int(r['red_dn']) != int(b[dr, dc]) or int(r['fmask']) != int(f[dr, dc]) \
           or int(r['present']) != int(pres[dr, dc]) or int(r['accepted']) != int(acc[dr, dc]):
            bad += 1
    check(f'patch{p}_pixel_reextraction', bad == 0, {'mismatched_pixels': bad})
    inner = [r for r in rs if (int(r['cell']) % 1024) // 32 < 16 and int(r['cell']) % 32 < 16]
    R.setdefault('inner_16x16_stats', {})[str(p)] = {
        'pixels': len(inner), 'present': sum(int(r['present']) for r in inner),
        'accepted': sum(int(r['accepted']) for r in inner),
        'present_ratio': sum(int(r['present']) for r in inner) / 256,
        'accepted_ratio': sum(int(r['accepted']) for r in inner) / 256}

# 5. window file georeference vs source
for p, w in sorted(win_meta.items()):
    for tag in ('B04', 'Fmask'):
        fp = mdir / f'patch{p}_{tag}.tif'
        with rasterio.open(fp) as ds:
            ok = (ds.width == 32 and ds.height == 32 and str(ds.crs) == crs_src
                  and abs(ds.transform.a - 30) < 1e-9 and abs(ds.transform.e + 30) < 1e-9
                  and abs(ds.transform.c - (t_src.c + 30 * w['col'])) < 1e-6
                  and abs(ds.transform.f - (t_src.f - 30 * w['row'])) < 1e-6)
            check(f'patch{p}_{tag}_georef', ok,
                  {'transform': list(ds.transform)[:6], 'crs': str(ds.crs)})

# 6. boundary fixtures (synthetic, independent of tile content)
fx = []
b_row = np.array([[0, -9999]]); f_row = np.array([[0, 0]])
pres, acc = pred(b_row, f_row)
fx.append({'case': 'DN0_Fmask0', 'present': int(pres[0, 0]), 'accepted': int(acc[0, 0]),
           'expect': 'present=1 accepted=1 (valid zero covers)'})
fx.append({'case': 'nodata_Fmask0', 'present': int(pres[0, 1]), 'accepted': int(acc[0, 1]),
           'expect': 'present=0 accepted=1 (nodata yields no obs event)'})
check('boundary_fixture_dn0', fx[0]['present'] == 1 and fx[0]['accepted'] == 1)
check('boundary_fixture_nodata', fx[1]['present'] == 0)
R['boundary_fixtures'] = fx

R['verdict'] = 'PASS' if R['failures'] == 0 else 'FAIL'
R['manifest'] = str(mdir)
R['exit_code'] = 1 if R['failures'] else 0
(RUN / 'verify_report.json').write_text(json.dumps(R, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'run': str(RUN), 'checks': len(R['checks']), 'failures': R['failures'],
                  'verdict': R['verdict'], 'inner_stats': R.get('inner_16x16_stats')}))
sys.exit(R['exit_code'])

"""Verify and archive a chunked cloud handoff without editing production sources."""
import base64
import hashlib
import io
import json
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'runs/codex_cloud_handoff_20261123_144725_169483'
chunks = json.loads((RUN / 'native_handoff_chunks.json').read_text(encoding='utf-8'))
chunks.sort(key=lambda c: c['index'])
assert [c['index'] for c in chunks] == list(range(3))
assert all(c['total'] == 3 and c['archive_bytes'] == 21612 for c in chunks)
expected = '9934c3b95d7ab364bd59841071614ed4a14e8f4e10c216ab5b974aaf6967b090'
assert all(c['archive_sha256'] == expected for c in chunks)
data = base64.b64decode(''.join(c['base64_chunk'] for c in chunks), validate=True)
assert len(data) == 21612 and hashlib.sha256(data).hexdigest() == expected
archive = RUN / 'evidencestream-b2-native-handoff.tar.xz'
with archive.open('xb') as f:
    f.write(data)
dest = RUN / 'native_received'
dest.mkdir(exist_ok=False)
with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as t:
    members = t.getmembers()
    assert len(members) < 200 and sum(m.size for m in members) < 20_000_000
    contents = {}
    for m in members:
        path = PurePosixPath(m.name)
        assert m.isfile() and not path.is_absolute() and '..' not in path.parts and '\\' not in m.name
        assert m.name not in contents
        contents[m.name] = t.extractfile(m).read()
    manifest = json.loads(contents['file-manifest.json'])
    assert set(contents) == {row['path'] for row in manifest} | {'file-manifest.json'}
    for row in manifest:
        b = contents[row['path']]
        assert len(b) == row['bytes'] and hashlib.sha256(b).hexdigest() == row['sha256'], row['path']
    for name, b in contents.items():
        target = (dest / name).resolve()
        assert target.is_relative_to(dest.resolve())
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as f:
            f.write(b)
receipt = dict(status='RECEIVED_HASH_VERIFIED_NOT_CODE_REVIEWED', archive_sha256=expected,
               archive_bytes=len(data), files=len(contents), destination=str(dest),
               production_sources_modified=False)
(RUN / 'native_receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
print(json.dumps(receipt, indent=2))

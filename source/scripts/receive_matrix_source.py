"""Receive and inspect the frozen four-way review archive, without running it."""
import base64
import hashlib
import io
import json
import tarfile
from pathlib import Path, PurePosixPath

RUN = Path(__file__).resolve().parents[1] / 'runs/codex_cloud_handoff_20261123_144725_169483'
chunks = sorted(json.loads((RUN / 'matrix_source_chunks.json').read_text()), key=lambda c: c['index'])
expected = '100932f73e181348cc671ed5ffe62a35a57ebfddedcdcaa60c759ca890cc2705'
assert [c['index'] for c in chunks] == list(range(4))
assert all(c['total'] == 4 and c['archive_bytes'] == 29652 and c['archive_sha256'] == expected for c in chunks)
data = base64.b64decode(''.join(c['base64_chunk'] for c in chunks), validate=True)
assert len(data) == 29652 and hashlib.sha256(data).hexdigest() == expected
archive = RUN / 'evidencestream-matrix-source-review.tar.xz'
if archive.exists():
    assert archive.read_bytes() == data
else:
    with archive.open('xb') as f:
        f.write(data)
dest = RUN / 'matrix_source_received'
dest.mkdir(exist_ok=True)
assert not list(dest.iterdir()), 'Refuse to overwrite a previous extraction'
contents = {}
with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as tar:
    members = tar.getmembers()
    assert len(members) < 1000 and sum(m.size for m in members) < 100_000_000
    for member in members:
        path = PurePosixPath(member.name)
        assert not path.is_absolute() and '..' not in path.parts
        assert '\\' not in member.name and ':' not in member.name
        if member.isdir():
            continue
        name = path.as_posix()
        assert member.isfile() and name not in contents
        contents[name] = tar.extractfile(member).read()
    for name, content in contents.items():
        target = (dest / name).resolve()
        assert target.is_relative_to(dest.resolve())
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as f:
            f.write(content)
receipt = dict(status='ARCHIVE_HASH_VERIFIED_CONTENTS_NOT_YET_REVIEWED', archive_bytes=len(data),
               archive_sha256=expected, files=len(contents), paths=sorted(contents),
               production_sources_modified=False)
(RUN / 'matrix_source_receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
print(json.dumps(receipt, indent=2))

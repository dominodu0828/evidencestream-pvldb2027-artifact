"""Generate machine-readable B2 minimal-acceptance fixtures (supplement §3.1).

Each fixture: reset=true, full universe/queries, ordered events, per-step action,
accepted-log count, and COMPLETE expected outputs for every query. Expected
outputs are asserted by hand (transcribed from the supplement's table) and then
materialized from B0's exact encoding, so the embedded values are byte-identical
to the contract oracle. No ellipses or prose expectations.

Output: experiments/b2_fixtures_v1/<fixture>.json + manifest.json (hashes).
"""
import hashlib, json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from engines import B0

OUT = ROOT / 'experiments' / 'b2_fixtures_v1'
OUT.mkdir(parents=True, exist_ok=True)

U = [[0, 0], [1, 0], [0, 1]]
QUERIES_BASE = {'all': [list(k) for k in U], 'empty': []}
QUERIES_MOVE = {'all': [list(k) for k in U], 'a_only': [[0, 0]], 'c_only': [[0, 1]], 'empty': []}

def obs(eid, entity, version, pos, value, op='upsert'):
    return dict(event_id=eid, kind='obs', entity_id=entity, version=version, op=op,
                cell=pos[0], bucket=pos[1], value=value)

def claim(eid, version, pos, covered):
    return dict(event_id=eid, kind='claim', entity_id=f'{pos[0]}:{pos[1]}', version=version,
                op='set', cell=pos[0], bucket=pos[1], covered=covered)

A = (0, 0)   # a
C = (0, 1)   # c=(0,1) as (cell,bucket) per the supplement

R3 = 1 / 3  # exact double used by out(); compared by float equality

FIXTURES = [
    {
        'fixture_id': 'F1_last_entity_retract',
        'purpose': 'Last effective entity retract drops coverage; retract of one entity must not remove the other entity at the same cell.',
        'universe': U, 'queries': QUERIES_BASE,
        'events': [
            claim('ca1', 1, A, 1),
            obs('A1', 'A', 1, A, 0),
            obs('C1', 'C', 1, A, 5),
            obs('A2', 'A', 2, A, 0, 'retract'),
            obs('C2', 'C', 2, A, 0, 'retract'),
        ],
        'hand_expected_all': [(0, 0, 0), (1, 0, 1), (2, 5, 1), (1, 5, 1), (0, 0, 0)],
        'hand_log_counts': [1, 2, 3, 4, 5],
    },
    {
        'fixture_id': 'F2_true_late_old_version',
        'purpose': 'A previously unused version below the current maximum is genuinely accepted, logged, and changes no output.',
        'universe': U, 'queries': QUERIES_BASE,
        'events': [
            claim('ca1', 1, A, 1),
            obs('X3', 'X', 3, A, 9),
            obs('Xlate', 'X', 2, A, 99),
        ],
        'hand_expected_all': [(0, 0, 0), (1, 9, 1), (1, 9, 1)],
        'hand_log_counts': [1, 2, 3],
    },
    {
        'fixture_id': 'F3_tombstone_no_resurrection',
        'purpose': 'Tombstone without prior effective position is a valid no-op; a later unused version below the tombstone does not resurrect.',
        'universe': U, 'queries': QUERIES_BASE,
        'events': [
            claim('ca1', 1, A, 1),
            obs('X4r', 'X', 4, A, 9, 'retract'),
            obs('X2late', 'X', 2, A, 9),
        ],
        'hand_expected_all': [(0, 0, 0), (0, 0, 0), (0, 0, 0)],
        'hand_log_counts': [1, 2, 3],
    },
    {
        'fixture_id': 'F4_move_to_accepted_position',
        'purpose': 'Relocation into an accepted cell: raw entity moves atomically (no intermediate snapshot); per-query outputs catch a failed move that the all-query alone would miss.',
        'universe': U, 'queries': QUERIES_MOVE,
        'events': [
            claim('ca1', 1, A, 1),
            claim('cc1', 1, C, 1),
            obs('X1', 'X', 1, A, 9),
            obs('X2', 'X', 2, C, 9),
        ],
        'hand_expected': {
            'all': [(0, 0, 0), (0, 0, 0), (1, 9, 1), (1, 9, 1)],
            'a_only': [(0, 0, 0), (0, 0, 0), (1, 9, 1), (0, 0, 0)],
            'c_only': [(0, 0, 0), (0, 0, 0), (0, 0, 0), (1, 9, 1)],
        },
        'hand_log_counts': [1, 2, 3, 4],
    },
    {
        'fixture_id': 'F5_move_to_unaccepted_position',
        'purpose': 'Relocation into an uncovered cell removes the gated contribution while raw n/s are retained; a later acceptance restores it (raw vs gated distinction).',
        'universe': U, 'queries': QUERIES_MOVE,
        'events': [
            claim('ca1', 1, A, 1),
            obs('X1', 'X', 1, A, 9),
            obs('X2', 'X', 2, C, 9),
            claim('cc1', 1, C, 1),
        ],
        'hand_expected': {
            'all': [(0, 0, 0), (1, 9, 1), (0, 0, 0), (1, 9, 1)],
            'a_only': [(0, 0, 0), (1, 9, 1), (0, 0, 0), (0, 0, 0)],
            'c_only': [(0, 0, 0), (0, 0, 0), (0, 0, 0), (1, 9, 1)],
        },
        'hand_log_counts': [1, 2, 3, 4],
    },
    {
        'fixture_id': 'F6_occupied_version_conflict_and_replay',
        'purpose': 'Occupancy of ANY used (entity,version) is rejected even when below the current maximum; identical event_id+payload is replay; neither grows the accepted log.',
        'universe': U, 'queries': QUERIES_BASE,
        'events': [
            obs('Xv2', 'X', 2, A, 9),
            obs('Xv3', 'X', 3, A, 8),
            obs('Xv2_occupy', 'X', 2, A, 7),
            obs('Xv2', 'X', 2, A, 9),
        ],
        'hand_expected_all': [(0, 0, 0), (0, 0, 0), (0, 0, 0), (0, 0, 0)],
        'hand_actions': ['accepted', 'accepted', 'rejected', 'replay'],
        'hand_log_counts': [1, 2, 2, 2],
    },
]


manifest_fixtures = {}
for fx in FIXTURES:
    q = fx['queries']
    db = OUT / f'_oracle_{fx["fixture_id"]}.sqlite'
    if db.exists():
        db.unlink()
    eng = B0(db, fx['universe'], q)
    steps = [dict(step=0, action='initial', event_id=None,
                  outputs={k: list(v) for k, v in eng.read().items()},
                  accepted_log_count=0)]
    for i, e in enumerate(fx['events'], 1):
        action = 'accepted'
        try:
            accepted = eng.update(e)
            action = 'accepted' if accepted else 'replay'
        except ValueError:
            action = 'rejected'
        snap = eng.read()
        expected_hand = (fx.get('hand_expected') or {'all': fx['hand_expected_all']})
        for name, tuples in expected_hand.items():
            n, s, c = tuples[i - 1]
            got = snap[name]
            d = len(q[name])
            ratio = (c / d) if d else None
            assert got == (n, s, c, d, ratio), (fx['fixture_id'], i, name, got, (n, s, c, d, ratio))
        assert action == fx.get('hand_actions', ['accepted'] * len(fx['events']))[i - 1], (fx['fixture_id'], i, action)
        assert len(eng.log.history()) == fx['hand_log_counts'][i - 1], (fx['fixture_id'], i)
        steps.append(dict(step=i, action=action, event_id=e['event_id'],
                          outputs={k: list(v) for k, v in snap.items()},
                          accepted_log_count=len(eng.log.history())))
    eng.close()
    db.unlink()
    fx_doc = {
        'fixture_id': fx['fixture_id'],
        'schema': 'SEMANTICS_V1',
        'reset': True,
        'purpose': fx['purpose'],
        'source': '05_V2复核与B2合同补充_20261120.md §3.1 (hand-specified expectations transcribed verbatim)',
        'universe': fx['universe'],
        'queries': fx['queries'],
        'events': fx['events'],
        'expected': steps,
        'expectation_encoding': 'five-tuple arrays [n,s,covered,expected,ratio]; ratio is the exact double produced by the contract oracle (c/d or null); no string fractions',
        'notes': 'Per-step read happens only after the event is fully applied; relocation must be atomic (no intermediate snapshot observable). rejected/replay steps leave accepted_log_count unchanged.',
    }
    p = OUT / f'{fx["fixture_id"]}.json'
    p.write_text(json.dumps(fx_doc, ensure_ascii=False, indent=2), encoding='utf-8')
    manifest_fixtures[fx['fixture_id']] = {
        'bytes': p.stat().st_size,
        'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
        'events': len(fx['events']),
        'hand_assertions': 'all-query tuples, per-step action, accepted-log count asserted against B0 oracle encoding',
    }

(OUT / 'manifest.json').write_text(json.dumps({
    'protocol': 'B2_MINIMAL_ACCEPTANCE_FIXTURES_V1',
    'created_utc': '2026-11-20',
    'source': '05_V2复核与B2合同补充_20261120.md §3.1',
    'runner': 'tests/verify_b2_fixtures.py (--adapter for B2; --harness for existing methods)',
    'b2_status': 'NOT_RUN',
    'fixtures': manifest_fixtures,
}, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'out': str(OUT), 'fixtures': list(manifest_fixtures),
                  'hand_assertions': 'PASS (6 fixtures, every step)'}))

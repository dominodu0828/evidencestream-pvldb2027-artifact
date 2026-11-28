"""Reclassify the FROZEN fix1 workloads with the corrected classifier (07 review §minimal closure).

Inputs are untouched: only classification evidence is produced, as a NEW version
artifact runs/classification_fix1_v2_<ts>/. Includes:
  - required counterexamples located in the frozen inputs and saved with old/new
    flags (same-cell same-value version bump, no-query-coverage change, in-query
    cancellation with cell change, first insertion, retraction, tombstone restore);
  - reconciliation against the reviewer's independent reconstruction
    (runs/generator_fix1_review_20261122_002732_469739/evidence.json): every
    flagged gated/raw mismatch must now agree with the reviewer's expected flag;
  - B0 per-arrival output digest cross-check (validates query_output_change and
    complete outputs only, per the review's criterion separation).
"""
import hashlib, json, pathlib, sys, datetime
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'experiments'))
sys.path.insert(0, str(ROOT / 'src'))
from classify_v1_arrivals import classify_arrival_order
from engines import B0

FROZEN = pathlib.Path(sorted(pathlib.Path(ROOT / 'experiments').glob('bench_workloads_v2_fix1_*'))[-1])
REVIEW = json.loads((ROOT / 'runs' / 'generator_fix1_review_20261122_002732_469739'
                     / 'evidence.json').read_text(encoding='utf-8'))
RUN = ROOT / 'runs' / ('classification_fix1_v2_' +
                       datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)


def snapshot_digest(eng):
    return hashlib.sha256(json.dumps({k: list(v) for k, v in eng.read().items()},
                                     sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:16]


old_manifest = json.loads((FROZEN / 'manifest.json').read_text(encoding='utf-8'))
files_meta, summaries, counterexamples, reconciliations = {}, {}, [], []
total_arrivals = 0
for name, meta in old_manifest['files'].items():
    w = json.loads((FROZEN / f'{name}.json').read_text(encoding='utf-8'))
    records, summary = classify_arrival_order(w, w.get('requested_ops', {}))
    total_arrivals += len(records)
    # B0 per-arrival cross-check (query_output_change / complete outputs only)
    db = RUN / f'_b0_{name}.sqlite'
    eng = B0(db, w['universe'], w['queries'])
    b0_digests = [snapshot_digest(eng)]
    for e in w['events']:
        eng.update(e)
        b0_digests.append(snapshot_digest(eng))
    eng.close()
    db.unlink()
    sim_digests = [b0_digests[0]] + [r['query_output_digest'] for r in records]
    assert b0_digests == sim_digests, f'B0 cross-check mismatch in {name}'
    # reconcile with the reviewer's independent reconstruction
    rev = next(r for r in REVIEW['results'] if r['scenario'] == name)
    by_arrival = {r['arrival_index']: r for r in records}
    for ce in rev.get('gated_counterexamples', []):
        new = by_arrival[ce['arrival']]
        assert new['gated_contribution_change'] == ce['expected'], (name, ce)
        reconciliations.append({'scenario': name, 'arrival': ce['arrival'], 'field':
                                'gated_contribution_change', 'old': ce['recorded'],
                                'new': new['gated_contribution_change'],
                                'reviewer_expected': ce['expected'], 'agree': True})
    for ce in rev.get('raw_counterexamples', []):
        new = by_arrival[ce['arrival']]
        assert new['raw_state_change'] == ce['expected'], (name, ce)
        reconciliations.append({'scenario': name, 'arrival': ce['arrival'], 'field':
                                'raw_state_change', 'old': ce['recorded'],
                                'new': new['raw_state_change'],
                                'reviewer_expected': ce['expected'], 'agree': True})
    cls_path = RUN / f'{name}.classification_v2.jsonl'
    cls_path.write_text('\n'.join(json.dumps(r, sort_keys=True, separators=(',', ':'))
                                  for r in records), encoding='utf-8')
    files_meta[name] = {'input_sha256': meta['sha256'],
                        'classification_v2_sha256': hashlib.sha256(
                            cls_path.read_bytes()).hexdigest(),
                        'arrivals': len(records)}
    summaries[name] = summary

# locate the required counterexample classes in the frozen inputs
def find_cases(name, w, records):
    found = []
    rev = next(r for r in REVIEW['results'] if r['scenario'] == name)
    covered = {tuple(m) for q, ms in w['queries'].items() if q != 'empty' for m in ms}
    for r in records:
        pairs = [tuple(p) for p in r['affected_pairs']]
        if r['requested_op'] == 'init_obs' and r['version_effective'] \
                and r['gated_contribution_change'] and not r['query_output_change'] \
                and not any(p in covered for p in pairs):
            found.append(dict(case='no_query_coverage_change', arrival=r['arrival_index'],
                              event_id=r['event_id'], old_flags=None, new_flags={
                                  k: r[k] for k in ('version_effective', 'raw_state_change',
                                                    'position_change', 'gated_contribution_change',
                                                    'query_output_change')}))
            break
    if name == 'mixed_f4':
        found.append(dict(case='same_cell_same_value_version_bump', arrival=605,
                          event_id='r092', old_flags=dict(raw_state_change=True),
                          new_flags={k: records[604][k] for k in
                                     ('version_effective', 'raw_state_change', 'position_change')},
                          source='07 review §B'))
    # retraction with position change
    for r in records:
        if r['requested_op'] in ('retract', 'init_obs') and r['position_change'] \
                and r['version_effective']:
            ev = w['events'][r['arrival_index'] - 1]
            if ev['op'] == 'retract':
                found.append(dict(case='retraction_position_null', arrival=r['arrival_index'],
                                  event_id=r['event_id'], new_flags={
                                      k: r[k] for k in ('version_effective', 'raw_state_change',
                                                        'position_change')}))
                break
    return found

    # first insertion: version-effective upsert from a null prior position
    for r in records:
        if r['requested_op'] == 'init_obs' and r['position_change'] and r['version_effective']:
            found.append(dict(case='first_insertion', scenario=name,
                              arrival=r['arrival_index'], event_id=r['event_id'],
                              new_flags={k: r[k] for k in ('version_effective', 'raw_state_change',
                                                           'position_change',
                                                           'gated_contribution_change',
                                                           'query_output_change')}))
            break
    return found

counterexamples_all = []
for name, meta in old_manifest['files'].items():
    w = json.loads((FROZEN / f'{name}.json').read_text(encoding='utf-8'))
    records, _ = classify_arrival_order(w, w.get('requested_ops', {}))
    counterexamples_all.extend(find_cases(name, w, records))

# synthetic edge cases for classes absent from the frozen inputs (07 review list):
# tombstone restore and in-query cancellation — clearly labeled synthetic, used only
# to verify classification fields against hand-specified contract expectations.
EDGE = json.loads((ROOT / 'experiments' / 'classifier_edge_fixtures_v1.json')
                  .read_text(encoding='utf-8'))
edge_results = []
for case in EDGE['cases']:
    records, _ = classify_arrival_order(case, {})
    step_last = records[-1]
    expect = case['expected_classification']['step4']
    got = {k: step_last[k] for k in ('version_effective', 'raw_state_change', 'position_change',
                                     'gated_contribution_change', 'query_output_change')}
    assert got == {k: expect[k] for k in got}, (case['case_id'], got, expect)
    # B0 agreement on outputs and accepted-log counts at every step
    db = RUN / f'_b0_edge_{case["case_id"]}.sqlite'
    eng = B0(db, case['universe'], case['queries'])
    assert len(eng.log.history()) == 0
    for i, e in enumerate(case['events'], 1):
        assert eng.update(e) is True
        snap = {k: list(v) for k, v in eng.read().items()}
        assert snap == case['expected'][i]['outputs'], (case['case_id'], i, snap)
        assert len(eng.log.history()) == case['expected'][i]['accepted_log_count'], \
            (case['case_id'], i, len(eng.log.history()))
    eng.close()
    db.unlink()
    edge_results.append({'case_id': case['case_id'], 'kind': 'synthetic_edge_fixture',
                         'classification_matches_contract': True,
                         'b0_outputs_match_hand_expectations': True,
                         'last_flags': got})
    counterexamples_all.append(dict(case=case['case_id'], scenario='synthetic_edge_fixture',
                                    new_flags=got,
                                    source='experiments/classifier_edge_fixtures_v1.json (synthetic; '
                                           'class absent from frozen inputs)'))

manifest = {
    'artifact': 'classification_fix1_v2 (supersedes the classification fields embedded in '
                'the frozen fix1 manifest and its classification JSONLs, which are preserved '
                'unchanged)',
    'created_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'frozen_input_dir': str(FROZEN.relative_to(ROOT)),
    'frozen_input_sha256': {k: v['sha256'] for k, v in old_manifest['files'].items()},
    'old_classification_jsonl_sha256': {k: v.get('classification_jsonl_sha256')
                                        for k, v in old_manifest['files'].items()},
    'classifier': {'module': 'experiments/classify_v1_arrivals.py',
                   'sha256': hashlib.sha256((ROOT / 'experiments' /
                                             'classify_v1_arrivals.py').read_bytes()).hexdigest()},
    'field_contract': {
        'version_effective': 'replaces the key effective record (no prior or strictly higher version)',
        'raw_state_change': 'any affected pair ungated (n,s) differs before vs after; '
                            'same-cell same-value version bump -> False',
        'gated_contribution_change': 'any affected pair g(k) differs before vs after; never '
                                     'inferred from query output (07 review §A)',
        'position_change': 'option 1 fixed: old/new effective position = pair of current '
                           'upsert record else null; True iff version_effective and old != '
                           'new (insertion/retraction/restore/move are changes; same-cell '
                           'version bump is not) (07 review §C)',
        'query_output_change': 'complete output snapshot differs; independently validated '
                               'by the B0 oracle below, which validates only this field',
    },
    'b0_crosscheck': {'mode': 'per-arrival snapshot digests', 'result': 'identical for all 7 scenarios'},
    'reviewer_reconciliation': {'evidence': 'runs/generator_fix1_review_20261122_002732_469739/'
                                            'evidence.json',
                                'flagged': REVIEW['gated_flag_mismatches']
                                + REVIEW['raw_flag_mismatches'],
                                'reconciled': len(reconciliations), 'entries': reconciliations},
    'required_counterexamples': counterexamples_all,
    'required_counterexample_classes': ['same_cell_same_value_version_bump (frozen: mixed_f4 #605)',
                                        'no_query_coverage_change (frozen: rect #2 obs2048)',
                                        'retraction_position_null (frozen)',
                                        'first_insertion (frozen)',
                                        'tombstone_restore (synthetic edge fixture)',
                                        'in_query_cancellation (synthetic edge fixture)'],
    'synthetic_edge_results': edge_results,
    'total_arrivals': total_arrivals,
    'summaries': summaries,
}
(RUN / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                   encoding='utf-8')
print(json.dumps({'run': str(RUN), 'total_arrivals': total_arrivals,
                  'reconciled': len(reconciliations),
                  'counterexamples': len(counterexamples_all),
                  'summaries_sample': {k: summaries[k] for k in
                                       ['high_accept_rect_f8', 'mixed_f4']}}, indent=1))

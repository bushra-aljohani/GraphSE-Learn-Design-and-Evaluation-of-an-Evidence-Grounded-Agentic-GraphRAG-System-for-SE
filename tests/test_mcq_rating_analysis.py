"""Offline tests for the D-3 rating analysis, on SYNTHETIC ratings only.
No sealed file or real output is read."""
import math
import pytest
from scripts import analyze_mcq_ratings as an
Y, N = ('yes', 'no')

def rating(sba=Y, key=Y, grounded=Y, concept=Y, answer='A'):
    return {'p1_own_answer': answer, 'p1_single_best_answer': sba, 'p2_key_correct': key, 'p2_grounded': grounded, 'p2_tests_named_concept': concept}

def test_acceptance_needs_all_four_yes():
    assert an.accepted(rating())
    for field in ('sba', 'key', 'grounded', 'concept'):
        assert not an.accepted(rating(**{field: N}))

def test_statistics_match_hand_computed_values():
    assert [round(x, 3) for x in an.wilson(13, 30)] == [0.274, 0.608]
    assert an.mcnemar_exact(5, 1) == pytest.approx(2 * (1 + 6) / 64)
    assert an.mcnemar_exact(0, 0) == 1.0
    x = [Y] * 20 + [Y] * 5 + [N] * 10 + [N] * 15
    y = [Y] * 20 + [N] * 5 + [Y] * 10 + [N] * 15
    assert an.kappa(x, y) == pytest.approx(0.4)
    assert an.ac1(x, y) == pytest.approx((0.7 - 0.495) / 0.505)
    assert math.isnan(an.kappa([Y, Y], [Y, Y]))
    assert an.ac1([Y, Y], [Y, Y]) == pytest.approx(1.0)

def synthetic():
    """6 eligible concepts in 3 families; 3 original-sample concepts; 2 A2 legacy items."""
    eligible = {f'E{i}' for i in range(6)}
    original = {'E0', 'E1', 'E2', 'G0', 'G1'}
    family = {'E0': 'F1', 'E1': 'F1', 'E2': 'F2', 'E3': 'F2', 'E4': 'F3', 'E5': 'F3', 'G0': 'F4', 'G1': 'F5'}
    items, main = ([], {})
    ecd_ok = {'E0': True, 'E1': True, 'E2': True, 'E3': False, 'E4': True, 'E5': False}
    leg_ok = {'E0': False, 'E1': True, 'E2': False, 'E3': False, 'E4': False, 'E5': True}
    gate = {'E0': True, 'E1': True, 'E2': False, 'E3': True, 'E4': True, 'E5': False}
    for cid in sorted(eligible):
        for arm, ok in (('ecd', ecd_ok[cid]), ('legacy', leg_ok[cid])):
            rid = f'{arm}-{cid}'
            items.append({'review_id': rid, 'arm': arm, 'concept_id': cid, 'scope': 'a', 'key': 'A', 'auto_check_passed': gate[cid] if arm == 'ecd' else False, 'judge_key_agreement': cid != 'E1' if arm == 'ecd' else None})
            main[rid] = rating() if ok else rating(key=N)
    for cid, ok in (('G0', True), ('G1', False)):
        rid = f'legacy-{cid}'
        items.append({'review_id': rid, 'arm': 'legacy', 'concept_id': cid, 'scope': 'b', 'key': 'A', 'auto_check_passed': False})
        main[rid] = rating() if ok else rating(grounded=N)
    main['ecd-E3']['p1_own_answer'] = 'B'
    main['legacy-E0']['p1_own_answer'] = 'unsure'
    second = {rid: dict(main[rid]) for rid in sorted(main)[:6]}
    second[sorted(main)[0]]['p2_key_correct'] = N if main[sorted(main)[0]]['p2_key_correct'] == Y else Y
    abstentions = [{'supports_knowledge_item': v} for v in (N, N, N, Y, 'unsure')]
    return (items, main, second, abstentions, original, eligible, family)

def coverage():
    """One start per concept and arm. ECD abstains on G0-G2; legacy has no item for G2."""
    cells = {'E0': ('KA03', 'rich'), 'E1': ('KA03', 'rich'), 'E2': ('KA03', 'rich'), 'E3': ('KA03', 'expandable'), 'E4': ('KA04', 'rich'), 'E5': ('KA04', 'rich'), 'G0': ('KA04', 'sparse'), 'G1': ('KA05', 'rich'), 'G2': ('KA05', 'rich')}
    return [{'concept_id': cid, 'arm': arm, 'ka_id': ka, 'stratum': st, 'produced': cid.startswith('E') if arm == 'ecd' else cid != 'G2'} for cid, (ka, st) in cells.items() for arm in ('ecd', 'legacy')]

def test_analysis_on_synthetic_ratings(tmp_path):
    result = an.analyze(*synthetic(), reps=500, coverage=coverage(), min_pairs_for_test=1)
    acc = {(r['subset'], r['arm']): r for r in result['acceptance']}
    assert (acc['eligible_40', 'ecd']['k'], acc['eligible_40', 'ecd']['n']) == (4, 6)
    assert (acc['eligible_40', 'legacy']['k'], acc['eligible_40', 'legacy']['n']) == (2, 6)
    assert (acc['original_57', 'legacy']['k'], acc['original_57', 'legacy']['n']) == (2, 5)
    assert (acc['pooled', 'legacy']['k'], acc['pooled', 'legacy']['n']) == (3, 8)
    a1 = result['a1']
    assert (a1['pairs'], a1['ecd_only'], a1['legacy_only']) == (6, 3, 1)
    assert a1['difference_ecd_minus_legacy'] == pytest.approx((4 - 2) / 6)
    assert a1['mcnemar_exact_p'] == pytest.approx(an.mcnemar_exact(3, 1)) and a1['families'] == 3
    assert a1['cluster_bootstrap_ci_low'] <= a1['difference_ecd_minus_legacy'] <= a1['cluster_bootstrap_ci_high']
    assert (result['a2']['k'], result['a2']['n']) == (1, 2)
    a3 = result['a3']
    assert a3['confusion'] == {'tp': 3, 'fp': 1, 'fn': 1, 'tn': 1}
    assert (a3['auto_gated_ecd']['k'], a3['auto_gated_ecd']['n']) == (3, 4)
    assert a3['sensitivity']['rate'] == pytest.approx(0.75) and a3['specificity']['rate'] == pytest.approx(0.5)
    assert a3['precision']['rate'] == pytest.approx(0.75)
    agree = {r['criterion']: r for r in result['agreement']}
    assert agree['p2_key_correct']['n'] == 6 and agree['p2_key_correct']['percent_agreement'] == pytest.approx(5 / 6)
    assert agree['p1_single_best_answer']['percent_agreement'] == 1.0
    absn = {r['answer']: r for r in result['abstention']}
    assert (absn['no']['k'], absn['no']['n']) == (3, 5)
    assert (result['judge_key_disagreement']['k'], result['judge_key_disagreement']['n']) == (1, 6)
    step1 = {r['arm']: r for r in result['step1_key_match']}
    assert (step1['ecd']['k'], step1['ecd']['n']) == (5, 6) and (step1['legacy']['k'], step1['legacy']['n']) == (7, 8)
    yld = {(r['ka_id'], r['stratum'], r['arm']): r for r in result['yield']}
    assert (yld['all', 'all', 'ecd']['k'], yld['all', 'all', 'ecd']['n']) == (6, 9)
    assert (yld['all', 'all', 'legacy']['k'], yld['all', 'all', 'legacy']['n']) == (8, 9)
    assert (yld['KA05', 'rich', 'ecd']['k'], yld['KA05', 'rich', 'legacy']['k'], yld['KA05', 'rich', 'legacy']['n']) == (0, 1, 2)
    assert [k[:2] for k in yld][::2] == [('KA03', 'rich'), ('KA03', 'expandable'), ('KA04', 'rich'), ('KA04', 'sparse'), ('KA05', 'rich'), ('all', 'all')]
    names = an.write_tables(result, tmp_path)
    assert {'yield_by_cell', 'judge_key_disagreement', 'step1_key_match'} <= set(names)
    for name in names:
        assert (tmp_path / f'{name}.csv').exists() and (tmp_path / f'{name}.tex').read_text().startswith('\\begin{table}')

def test_tables_are_paper_ready(tmp_path):
    result = an.analyze(*synthetic(), reps=300, coverage=coverage(), min_pairs_for_test=1)
    names = an.write_tables(result, tmp_path, caption_prefix='SYNTHETIC PREVIEW – ')
    for name in names:
        tex = (tmp_path / f'{name}.tex').read_text(encoding='utf-8')
        text = tex + (tmp_path / f'{name}.csv').read_text(encoding='utf-8')
        body = '\n'.join((line for line in tex.splitlines() if not line.startswith('\\label')))
        assert 'nan' not in text.lower() and '_' not in body.replace('\\_', '')
        assert '\\toprule' in tex and '\\midrule' in tex and ('\\bottomrule' in tex) and ('\\hline' not in tex)
        assert '\\caption{SYNTHETIC PREVIEW -- ' in tex
    acc = (tmp_path / 'acceptance_by_arm.csv').read_text(encoding='utf-8').splitlines()
    assert acc[0] == 'Subset,Arm,Accepted,n,Rate,95% CI'
    assert acc[1] == f'Original sample (57),ECD,3,3,1.000,"{an._ci(*an.wilson(3, 3))}"'
    a1 = (tmp_path / 'a1_paired.csv').read_text(encoding='utf-8').splitlines()
    assert a1[0] == 'Metric,Value' and all((line.count(',') <= 1 or line.endswith('"') for line in a1))
    assert '& Value' in (tmp_path / 'a1_paired.tex').read_text(encoding='utf-8')
    agree = (tmp_path / 'agreement.tex').read_text(encoding='utf-8')
    sba = next((line for line in agree.splitlines() if line.startswith('Single best answer')))
    assert '---\\textsuperscript{a}' in sba and '1.000' in sba
    assert '$\\kappa$ undefined when ratings show no variation; AC1 reported.' in agree
    assert 'κ undefined when ratings show no variation; AC1 reported.' in (tmp_path / 'agreement.csv').read_text(encoding='utf-8')
    assert 'null' in (tmp_path / 'analysis.json').read_text(encoding='utf-8')

def test_blank_cells_are_missing_not_imputed(tmp_path):
    """D-4: the second rater left "single best answer" blank on some overlap items. Those pairs drop
    out of that criterion (and computed acceptance) only; a blank main-rater label is an error."""
    items, main, second, *rest = synthetic()
    overlap = sorted(second)
    for rid in overlap[:2]:
        second[rid]['p1_single_best_answer'] = ''
    result = an.analyze(items, main, second, *rest, reps=300, coverage=coverage())
    agree = {r['criterion']: r for r in result['agreement']}
    assert agree['p1_single_best_answer']['n'] == 4 and agree['acceptance']['n'] == 4
    assert agree['p2_key_correct']['n'] == 6 and agree['own_answer']['n'] == 6
    assert agree['p1_single_best_answer']['blank_cells'] == {'main': 0, 'second': 2}
    an.write_tables(result, tmp_path)
    tex = (tmp_path / 'agreement.tex').read_text(encoding='utf-8')
    note = 'n = 4 for single best answer and computed acceptance; 2 cells left blank by rater B.'
    assert note in tex and note in (tmp_path / 'agreement.csv').read_text(encoding='utf-8')
    assert any((line.startswith('Single best answer & 4\\textsuperscript{b}') for line in tex.splitlines()))
    main[overlap[0]]['p2_grounded'] = ''
    with pytest.raises(ValueError, match='Main-rater labels are incomplete'):
        an.analyze(items, main, second, *rest, reps=300, coverage=coverage())

def test_small_n_is_descriptive_only(tmp_path):
    """D-6: with fewer than MIN_PAIRS_FOR_TEST concept pairs, A1 runs no McNemar test and no
    bootstrap; the table says "descriptive only" instead of a p-value."""
    assert an.MIN_PAIRS_FOR_TEST == 20
    a1 = an.analyze(*synthetic(), reps=300, coverage=coverage())['a1']
    assert a1['pairs'] == 6 and a1['mcnemar_exact_p'] is None and (a1['cluster_bootstrap_ci_low'] is None)
    assert a1['inference'] == 'descriptive only (n pairs < 20)'
    assert a1['difference_ecd_minus_legacy'] == pytest.approx(2 / 6)
    an.write_tables(an.analyze(*synthetic(), reps=300, coverage=coverage()), tmp_path)
    text = (tmp_path / 'a1_paired.csv').read_text(encoding='utf-8')
    assert 'Descriptive only (fewer than 20 concept pairs)' in text and 'McNemar' not in text

def test_empty_sets_are_reported_as_not_estimable(tmp_path):
    """D-7: no A2 items and no judge-rejected ECD items rated -> "not estimable", never a rate."""
    items, main, second, abstentions, original, eligible, family = synthetic()
    items = [it for it in items if it['scope'] == 'a']
    for it in items:
        it['auto_check_passed'] = it['arm'] == 'ecd'
        if it['arm'] == 'ecd':
            main[it['review_id']] = rating()
    result = an.analyze(items, main, second, abstentions, original, eligible, family, reps=200, coverage=coverage())
    assert result['a2']['n'] == 0 and result['a3']['specificity']['n'] == 0
    an.write_tables(result, tmp_path)
    a2 = (tmp_path / 'a2_no_gate.csv').read_text(encoding='utf-8').splitlines()[1]
    assert a2.endswith(',0,0,not estimable,—')
    assert 'Judge specificity,0,0,not estimable,—' in (tmp_path / 'a3_no_judge.csv').read_text(encoding='utf-8')

def test_formatting_helpers():
    assert an._num(float('nan')) == an.DASH and an._num(None) == an.DASH and (an._num(0.25) == '0.250')
    assert an._ci(0.1, float('nan')) == an.DASH and an._ci(0.1, 0.25) == '[0.1, 0.25]'
    assert an._p(0.0004) == '< 0.001' and an._p(0.0625) == '0.062'

def test_bootstrap_is_seeded_and_deterministic():
    a = an.analyze(*synthetic(), reps=300, min_pairs_for_test=1)['a1']
    b = an.analyze(*synthetic(), reps=300, min_pairs_for_test=1)['a1']
    assert (a['cluster_bootstrap_ci_low'], a['cluster_bootstrap_ci_high']) == (b['cluster_bootstrap_ci_low'], b['cluster_bootstrap_ci_high'])

def test_real_run_refuses_without_confirmation():
    with pytest.raises(SystemExit, match='confirm-rating-complete'):
        an.main([])

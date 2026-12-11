from eval.system_validation.a1_knowledge_integrity.live_reconcile import compare_sets

def test_compare_sets_exact():
    result = compare_sets({'a', 'b'}, {'b', 'a'})
    assert result['exact']
    assert result['matched'] == 2

def test_compare_sets_reports_missing_and_unexpected():
    result = compare_sets({'a', 'b'}, {'b', 'c'})
    assert not result['exact']
    assert result['missing_sample'] == ['a']
    assert result['unexpected_sample'] == ['c']

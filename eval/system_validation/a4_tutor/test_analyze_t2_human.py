import csv
import json
from pathlib import Path
import pytest
from eval.system_validation.a4_tutor.analyze_t2_human import CRITERIA, cohen_kappa, gwet_ac1, validate_human_sheet

def copy_with_change(source: Path, target: Path, change) -> None:
    with source.open('r', encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        fields, rows = (list(reader.fieldnames or []), list(reader))
    change(rows)
    with target.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

def test_perfect_agreement_metrics_are_one():
    labels = ['correct', 'correct', 'partially_correct', 'incorrect']
    categories = CRITERIA['correctness']
    assert cohen_kappa(labels, labels, categories) == pytest.approx(1.0)
    assert gwet_ac1(labels, labels, categories) == pytest.approx(1.0)

def test_hr020_is_only_permitted_blank(completed_sheet, frozen_blank):
    result = validate_human_sheet(completed_sheet, frozen_blank)
    assert result['rows'] == 20
    assert result['exclusion']['review_id'] == 'HR020'
    assert sum(result['rating_counts']['evidence_handling'].values()) == 19

def test_blank_other_than_hr020_fails(tmp_path, completed_sheet, frozen_blank):
    changed = tmp_path / 'bad.csv'
    copy_with_change(completed_sheet, changed, lambda rows: rows[0].update(correctness=''))
    with pytest.raises(ValueError, match='HR001: invalid correctness'):
        validate_human_sheet(changed, frozen_blank)

def test_changed_frozen_input_fails(tmp_path, completed_sheet, frozen_blank):
    changed = tmp_path / 'bad.csv'
    copy_with_change(completed_sheet, changed, lambda rows: rows[0].update(learner_prompt='changed'))
    with pytest.raises(ValueError, match='frozen input changed'):
        validate_human_sheet(changed, frozen_blank)

def test_empty_asset_cell_matches_frozen_json_null(tmp_path, completed_sheet, frozen_blank):
    result = validate_human_sheet(completed_sheet, frozen_blank)
    assert result['rows'] == 20

@pytest.fixture
def completed_sheet() -> Path:
    return Path('[LOCAL_PATH]')

@pytest.fixture
def frozen_blank() -> Path:
    return Path('eval/system_validation/a4_tutor/artifacts/t2_preflight/human_review_20_blinded.csv')

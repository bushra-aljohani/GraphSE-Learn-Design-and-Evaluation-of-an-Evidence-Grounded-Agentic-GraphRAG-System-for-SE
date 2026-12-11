"""Read-only validation of the A1 artifact bundle, including source fingerprints."""
import json
from pathlib import Path
from assessment.foundation import load_pilot, q_matrix_proposal, verify_local_sources

def main():
    root = Path(__file__).resolve().parents[1]
    folder = root / 'assessment/pilot_a1'
    pilot = load_pilot(folder / 'pilot.v1.json')
    verify_local_sources(pilot, root)
    derived = q_matrix_proposal(pilot)
    if derived != json.loads((folder / 'q_matrix.proposal.v1.json').read_text()):
        raise ValueError('Q-matrix view has drifted from the mapping proposals')
    print(json.dumps({'stage': pilot.stage, 'competencies': len(pilot.competencies), 'blueprints': len(pilot.blueprints), 'worked_items': len(pilot.worked_items), 'multi_competency_proposals': sum((sum(row['values']) > 1 for row in derived['rows'])), 'source_verification': 'hashes and exact local spans match', 'human_approved_items': 0, 'held_out_items': 0, 'runtime_enabled': False}, indent=2))
if __name__ == '__main__':
    main()

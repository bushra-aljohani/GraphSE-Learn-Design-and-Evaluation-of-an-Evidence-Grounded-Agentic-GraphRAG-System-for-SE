"""
Orchestrates the full Phase 2 Layer-B pilot pipeline (STEPs 1-9) in order,
once PARSER_CHOICE is decided (data/parser_bakeoff.md) and the needed API
keys are in .env. Steps 0 (bake-off) and the bake-off page selection are
NOT included here - they're one-time, run manually before this.

Stops immediately if any step fails (each step script already validates its
own required inputs/env vars and raises a clear error).

Usage:
    python scripts/run_pilot_pipeline.py
"""
import subprocess
import sys
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
STEPS = [('Step 1: parse pilot KAs', 'ingestion/parse_pilot.py'), ('Step 2: align leaves', 'ingestion/align_leaves.py'), ('Step 3a: build chunks', 'ingestion/build_chunks.py'), ('Step 3b: embed chunks', 'ingestion/embed_chunks.py'), ('Step 4: extract concepts', 'ingestion/extract_concepts.py'), ('Step 5: provenance gate', 'ingestion/provenance_gate.py'), ('Step 6: canonicalize', 'ingestion/canonicalize.py'), ('Step 7: judge pass', 'ingestion/judge_pass.py'), ('Step 8: route items', 'ingestion/route_items.py'), ('Step 9a: generate Layer-B cypher', 'scripts/generate_layer_b_cypher.py'), ('Step 9b: load + verify Layer-B', 'scripts/load_layer_b.py')]

def main():
    for label, rel_path in STEPS:
        print(f"\n{'=' * 70}\n{label}  ({rel_path})\n{'=' * 70}")
        result = subprocess.run([sys.executable, str(REPO_ROOT / rel_path)], cwd=REPO_ROOT)
        if result.returncode != 0:
            print(f'\nFAILED at: {label}', file=sys.stderr)
            sys.exit(result.returncode)
    print('\nPilot pipeline complete.')
if __name__ == '__main__':
    main()

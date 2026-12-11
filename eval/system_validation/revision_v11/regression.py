"""Additional v1.1 regressions; isolated SQLite, no network or model calls."""
from __future__ import annotations
import json
import os
from pathlib import Path
import socket
import sys
import time
import unittest
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
RUN = Path(__file__).resolve().parent / 'artifacts' / time.strftime('run_%Y%m%d_%H%M%S')
RUN.mkdir(parents=True, exist_ok=False)
for key in list(os.environ):
    if any((word in key.upper() for word in ['API_KEY', 'DATABASE', 'SUPABASE', 'NEO4J', 'TOKEN', 'SECRET', 'PASSWORD', 'PROXY'])):
        os.environ.pop(key, None)
os.environ.update(BKT_RULE='standard', APP_ENV='test', PYTHONDONTWRITEBYTECODE='1')
import dotenv
dotenv.load_dotenv = lambda *a, **k: False
dotenv.dotenv_values = lambda *a, **k: {}
violations = []

def inside(path):
    try:
        return Path(os.fsdecode(path)).resolve().is_relative_to(RUN.resolve())
    except (TypeError, ValueError):
        return False

def guard(event, args):
    problem = None
    if event in ['socket.connect', 'socket.getaddrinfo', 'socket.sendto']:
        problem = 'network forbidden'
    elif event == 'sqlite3.connect' and str(args[0]) != ':memory:' and (not inside(args[0])):
        problem = 'database outside run'
    elif event == 'open' and (not isinstance(args[0], int)):
        name, mode, flags = args
        if (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND) and (not inside(name)):
            problem = 'write outside run'
        if Path(os.fsdecode(name)).name.startswith('.env'):
            problem = 'secret-file read forbidden'
    if problem:
        violations.append({'event': event, 'reason': problem})
        raise PermissionError(problem)
sys.addaudithook(guard)
from learner_model import db as storage
from learner_model import test_bank, v6_learning
from agents import orchestrator, v6_tutor_agent

class FixRegression(unittest.TestCase):

    def setUp(self):
        self.path = RUN / (self._testMethodName + '.db')
        self.db = storage.SQLiteDB(self.path)
        storage._db_singleton = self.db
        self.db.upsert_student('synthetic-student', 'synthetic-class')
        self.old_candidates = orchestrator.get_ka_concept_ids
        self.old_pick = orchestrator.pick_next_concept
        orchestrator.get_ka_concept_ids = lambda ka: []
        orchestrator.pick_next_concept = lambda *a, **kw: {'concept_id': None}
        self.db.put_record('test_item', 'synthetic-item', {'concept_id': 'synthetic-concept', 'concept_name': 'Synthetic concept', 'ka_id': 'KA03', 'question': 'Synthetic question', 'options': ['correct', 'incorrect'], 'correct_index': 0, 'explanation': 'Synthetic explanation'})
        self.db.put_record('test_attempt', 'synthetic-attempt', {'student_id': 'synthetic-student', 'item_key': 'synthetic-item', 'order': [0, 1]})

    def tearDown(self):
        self.db.conn.close()
        storage._db_singleton = None
        orchestrator.get_ka_concept_ids = self.old_candidates
        orchestrator.pick_next_concept = self.old_pick

    def crash_retry(self, first, retry, unsure=False):
        original = self.db.put_record

        def fail(namespace, key, payload, **kw):
            if namespace == 'test_attempt' and payload.get('result') is not None:
                raise OSError('injected result-save failure')
            return original(namespace, key, payload, **kw)
        self.db.put_record = fail
        with self.assertRaises(OSError):
            test_bank.answer_item('synthetic-student', 'synthetic-attempt', first, unsure)
        self.db.conn.close()
        self.db = storage.SQLiteDB(self.path)
        storage._db_singleton = self.db
        result = test_bank.answer_item('synthetic-student', 'synthetic-attempt', retry, False)
        repeated = test_bank.answer_item('synthetic-student', 'synthetic-attempt', retry, False)
        self.assertEqual(result, repeated)
        self.assertEqual(len(self.db.dump_rows('synthetic-student')['interactions']), 1)
        mastery = self.db.conn.execute('SELECT * FROM mastery_log').fetchall()
        self.assertEqual(len(mastery), 0 if unsure else 1)
        return result

    def test_correct_crash_retry_preserves_first_answer(self):
        self.assertEqual(self.crash_retry('0', '1')['grading']['label'], 'correct')

    def test_incorrect_crash_retry_preserves_first_answer(self):
        self.assertEqual(self.crash_retry('1', '0')['grading']['label'], 'incorrect')

    def test_unsure_crash_retry_logs_once_without_mastery(self):
        self.assertEqual(self.crash_retry(None, '0', True)['grading']['label'], 'unsure')

    def test_ownership_rejected_in_storage(self):
        self.db.upsert_student('other-student', 'synthetic-class')
        v6_learning.start_learning_session('synthetic-student', 'synthetic-session')
        with self.assertRaises(KeyError):
            v6_learning.start_learning_session('other-student', 'synthetic-session')

    def test_owner_can_reopen_session(self):
        first = v6_learning.start_learning_session('synthetic-student', 'synthetic-session')
        self.assertEqual(first, v6_learning.start_learning_session('synthetic-student', 'synthetic-session'))

    def problem(self, asset):
        return v6_tutor_agent._quality_problem({'answer': 'Synthetic explanation', 'citation_refs': [0], 'asset': asset}, 'create_example', [], None, 'Synthetic concept', request={'output_format': 'code'})

    def test_missing_code_rejected(self):
        self.assertIsNotNone(self.problem(None))

    def test_empty_code_rejected(self):
        self.assertIsNotNone(self.problem({'type': 'code', 'content': '   \n'}))

    def test_non_string_code_rejected(self):
        self.assertIsNotNone(self.problem({'type': 'code', 'content': 123}))

    def test_wrong_asset_type_rejected(self):
        self.assertIsNotNone(self.problem({'type': 'scenario', 'content': 'text'}))

    def test_code_asset_accepted(self):
        self.assertIsNone(self.problem({'type': 'code', 'content': 'assert 1 == 1'}))
if __name__ == '__main__':
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(FixRegression))
    summary = {'tests': result.testsRun, 'failures': len(result.failures), 'errors': len(result.errors), 'guard_violations': violations, 'external_model_calls': 0, 'run': str(RUN)}
    (RUN / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps(summary, indent=2))
    raise SystemExit(not result.wasSuccessful() or bool(violations))

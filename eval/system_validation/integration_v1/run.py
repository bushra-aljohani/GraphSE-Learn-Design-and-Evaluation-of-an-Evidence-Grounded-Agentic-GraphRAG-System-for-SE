"""Offline integration runner. No pytest discovery or application lifespan is used.

Run: python -B eval/system_validation/integration_v1/run.py
Each invocation preserves a new run, including failed assertions and harness errors.
"""
from __future__ import annotations
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import random
import socket
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
RUN = HERE / 'artifacts' / time.strftime('run_%Y%m%d_%H%M%S')
RUN.mkdir(parents=True, exist_ok=False)

def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str), encoding='utf-8')

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def source_manifest():
    files = []
    for folder in ('agents', 'api', 'auth', 'learner_model', 'retrieval', 'assessment'):
        files.extend((ROOT / folder).rglob('*.py'))
    files += [ROOT / 'eval/cost_ledger.py', ROOT / 'PROJECT_STATUS.md', ROOT / 'docs/deployment/access-model.md']
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in sorted(set(files))}
contract = json.loads((HERE / 'contract.json').read_text(encoding='utf-8'))
before = source_manifest()
save(RUN / 'manifest.json', {'source_hashes': before, 'contract_sha256': digest(HERE / 'contract.json'), 'harness_sha256': digest(Path(__file__)), 'seed': contract['seed'], 'python': sys.version, 'models': 'mock HTTP transport only', 'database': 'fresh SQLite per case', 'packages': {p: importlib.metadata.version(p) for p in ('fastapi', 'starlette', 'httpx', 'openai', 'langgraph')}, 'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())})
with (RUN / 'traceability.csv').open('w', newline='', encoding='utf-8') as f:
    w = csv.writer(f)
    w.writerow(['requirement_id', 'requirement', 'basis', 'case_id', 'technique', 'independent_oracle'])
    for req in contract['requirements']:
        for case in contract['cases']:
            if req['id'] in case['requirements']:
                w.writerow([req['id'], req['text'], req['basis'], case['id'], case['technique'], case['oracle']])
save(RUN / 'START.json', {'contract_frozen_before_execution': True, 'cases': len(contract['cases'])})
for key in list(os.environ):
    if any((s in key.upper() for s in ('API_KEY', 'DATABASE', 'SUPABASE', 'NEO4J', 'LANGSMITH', 'LANGCHAIN', 'TOKEN', 'SECRET', 'PASSWORD', 'STUDENT_DB', 'MCQ_', 'BKT_', 'PROXY'))):
        os.environ.pop(key, None)
os.environ.update(APP_ENV='test', OPENAI_API_KEY='synthetic-offline-key', BKT_RULE='standard', MCQ_SPEC_MODE='legacy', LANGCHAIN_TRACING_V2='false', LANGSMITH_TRACING='false', TMP=str(RUN), TEMP=str(RUN), TMPDIR=str(RUN), PYTHONDONTWRITEBYTECODE='1')
import dotenv
dotenv.load_dotenv = lambda *a, **k: False
dotenv.dotenv_values = lambda *a, **k: {}
guard_events = []
private_pair = threading.local()
original_pair = socket.socketpair

def socketpair(*args, **kwargs):
    private_pair.active = True
    try:
        return original_pair(*args, **kwargs)
    finally:
        private_pair.active = False
socket.socketpair = socketpair

def inside(path):
    try:
        return Path(os.fsdecode(path)).resolve().is_relative_to(RUN.resolve())
    except (TypeError, ValueError):
        return False

def guard(event, args):
    violation = None
    if event in ('socket.connect', 'socket.getaddrinfo', 'socket.sendto') and (not getattr(private_pair, 'active', False)):
        violation = 'network forbidden'
    elif event == 'sqlite3.connect' and str(args[0]) != ':memory:' and (not inside(args[0])):
        violation = 'database outside isolated run'
    elif event == 'open' and (not isinstance(args[0], int)):
        name, mode, flags = args
        write = (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        if write and (not inside(name)):
            violation = 'write outside isolated run'
        if Path(os.fsdecode(name)).name.startswith('.env'):
            violation = 'secret file read forbidden'
        if str(name).lower().endswith(('.db', '.sqlite', '.sqlite3')) and (not inside(name)):
            violation = 'non-fixture DB read forbidden'
    elif event in ('os.remove', 'os.rmdir', 'os.mkdir') and (not inside(args[0])):
        violation = 'filesystem mutation outside isolated run'
    elif event in ('os.rename', 'os.replace') and (not all((inside(p) for p in args[:2]))):
        violation = 'move outside isolated run'
    if violation:
        guard_events.append({'event': event, 'reason': violation, 'path': str(args[0]) if event in ('open', 'sqlite3.connect', 'os.mkdir', 'os.remove', 'os.rmdir') else None, 'stack': traceback.format_list(traceback.extract_stack(limit=8)[:-1])})
        raise PermissionError(violation)
sys.addaudithook(guard)
for event, args in [('socket.connect', (None, ('blocked.invalid', 443))), ('sqlite3.connect', (str(ROOT / 'never-open-this.db'),)), ('open', (str(ROOT / 'never-write-this.txt'), 'w', os.O_CREAT | os.O_WRONLY))]:
    try:
        sys.audit(event, *args)
    except PermissionError:
        pass
    else:
        raise AssertionError('Isolation guard failed')
save(RUN / 'guard_selftest.json', guard_events[:])
guard_events.clear()
import httpx
import openai
original_openai = openai.OpenAI
ACTIVE = None

class HarnessError(Exception):
    pass

def transport(request):
    c = ACTIVE
    payload = json.loads(request.content)
    if not c.queue:
        raise HarnessError('Unexpected model call: no mock response queued')
    response = c.queue.pop(0)
    c.model_calls.append({'request': payload, 'mock_response': response, 'mocked': True, 'external_cost_usd': 0})
    if response == 'HTTP500':
        return httpx.Response(500, json={'error': {'message': 'injected provider failure', 'type': 'server_error'}}, request=request)
    raw = response if isinstance(response, str) else json.dumps(response)
    return httpx.Response(200, json={'id': f'mock-{len(c.model_calls)}', 'object': 'chat.completion', 'created': 0, 'model': payload['model'], 'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': raw}}], 'usage': {'prompt_tokens': 100, 'completion_tokens': 40, 'total_tokens': 140}}, request=request)

def mock_openai(*args, **kwargs):
    kwargs.update(api_key='synthetic-offline-key', max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(transport), trust_env=False))
    return original_openai(*args, **kwargs)
openai.OpenAI = mock_openai
from fastapi.testclient import TestClient
from learner_model import db as dbmod
from learner_model import policy, v6_learning, test_bank, assessment_forms, parallel_forms
from auth import deps
from auth.service import AuthService
from eval import cost_ledger
from api import main, student_app
CONCEPTS = {'KA03': {'id': 'fixture-c03', 'name': 'Coupling', 'span': 'Coupling measures the degree of interdependence between modules in a software system.'}, 'KA04': {'id': 'fixture-c04', 'name': 'Assertions', 'span': 'Assertions check whether a stated condition holds at a specified execution point.'}, 'KA05': {'id': 'fixture-c05', 'name': 'Branch Coverage', 'span': 'Branch coverage measures whether decision outcomes have been exercised by tests.'}}

class GraphResult:

    def __init__(self, rows):
        self.rows = rows

    def data(self):
        return self.rows

class GraphDriver:

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def close(self):
        pass

    def run(self, query, **kwargs):
        ACTIVE.graph_calls.append({'query': query, 'parameters': kwargs})
        if 'HAS_PROVENANCE' in query and 'ka_id' in kwargs:
            c = CONCEPTS[kwargs['ka_id']]
            return GraphResult([{'id': c['id'], 'name': c['name']}])
        if 'SEQUENCE_PRECEDES' in query:
            return GraphResult([])
        raise HarnessError('Unspecified graph fixture query')
policy._get_driver = GraphDriver

class Engine:
    empty = False

    def citations_for_node(self, cid):
        c = next((x for x in CONCEPTS.values() if x['id'] == cid))
        return [] if self.empty else [{'node_id': cid, 'node_name': c['name'], 'page': 1, 'source_text_span': c['span'], 'source_book': 'SYNTHETIC TEST FIXTURE', 'source_chunk_id': 'fixture-only'}]

    def retrieve(self, query, **kwargs):
        c = next((x for x in CONCEPTS.values() if x['name'] in query))
        return {'citations': self.citations_for_node(c['id']), 'subgraph': {'nodes': [], 'edges': []}}

class Case:

    def __init__(self, spec):
        global ACTIVE
        ACTIVE = self
        self.spec = spec
        self.path = RUN / spec['id']
        self.path.mkdir()
        self.queue = []
        self.model_calls = []
        self.graph_calls = []
        self.http = []
        self.checks = []
        self.clients = []
        self.undos = []
        self.sid = 'synthetic-A'
        self.ka = spec['variant'] if spec['family'] == 'journey' else 'KA03'
        self.c = CONCEPTS[self.ka]
        self.cid = self.c['id']
        self.session = None
        self.database = self.path / 'synthetic.db'
        self.reopen()
        self.engine = Engine()
        main.engine = self.engine
        cost_ledger.DB_PATH = self.path / 'runs.db'
        cost_ledger.CSV_PATH = self.path / 'cost_ledger.csv'

        def mirror(category, payload, **kwargs):
            with (self.path / 'durable_mirror.jsonl').open('a', encoding='utf-8') as f:
                f.write(json.dumps({'category': category, 'payload': payload}, default=str) + '\n')
        cost_ledger.log_record = mirror
        v6_learning._recommendation_graph_cache = {'names': {x['id']: x['name'] for x in CONCEPTS.values()}, 'kas': {x['id']: k for k, x in CONCEPTS.items()}, 'predecessors': {}}
        random.seed(contract['seed'])
        self.client = self.login(self.sid)
        self.initial = self.snapshot()

    def reopen(self):
        if hasattr(self, 'db'):
            self.db.conn.close()
        self.db = dbmod.SQLiteDB(self.database)
        dbmod._db_singleton = self.db
        deps._service = None

    def login(self, sid):
        self.db.upsert_student(sid, 'synthetic_test')
        code = AuthService(self.db).issue_study_code(sid)
        cl = TestClient(student_app.app, base_url='https://testserver', raise_server_exceptions=False)
        self.clients.append(cl)
        r = cl.post('/auth/login', json={'code': code})
        if r.status_code != 200:
            raise HarnessError(f'Fixture login failed {r.status_code} {r.text}')
        return cl

    def request(self, method, path, data=None, *, client=None, csrf='valid', expected=200):
        cl = client or self.client
        headers = {} if csrf == 'absent' else {'X-CSRF-Token': cl.cookies.get('gs_csrf', '') if csrf == 'valid' else 'incorrect'}
        r = cl.request(method, path, json=data, headers=headers)
        try:
            body = r.json()
        except ValueError:
            body = r.text
        self.http.append({'method': method, 'path': path, 'request': data, 'status': r.status_code, 'body': body})
        if expected is not None:
            self.check('HTTP ' + method + ' ' + path, r.status_code, expected)
            if r.status_code != expected:
                raise AssertionError(f'Unexpected HTTP {r.status_code}: {body}')
        return body if expected is not None else r

    def check(self, name, actual, expected):
        ok = abs(actual - expected) < 1e-12 if isinstance(expected, float) else actual == expected
        self.checks.append({'name': name, 'expected': expected, 'actual': actual, 'passed': ok})
        return ok

    def snapshot(self):
        return {'mastery': self.db.all_mastery(self.sid), 'rows': self.db.dump_rows(self.sid), 'records': {n: self.db.list_records(n) for n in ('v6_learning_session', 'v6_conversation_turn', 'test_item', 'test_attempt', 'test_run', 'v6_misconception', 'item_exposure', 'assessment_completion')}}

    def mastery_count(self):
        return len(self.db.dump_rows(self.sid)['mastery_log'])

    def start_session(self):
        self.session = self.request('POST', '/v6/learning-sessions/start', {'student_id': self.sid})['session_id']
        return self.session

    def turn(self):
        return self.request('POST', f'/v6/learning-sessions/{self.session}/turns', {**self.base(), 'question': 'Explain', 'answer': self.c['span'], 'citations': self.engine.citations_for_node(self.cid)})

    def base(self):
        return {'student_id': self.sid, 'ka_id': self.ka, 'concept_id': self.cid, 'concept_name': self.c['name']}

    def reply(self, refs=None, asset=None):
        return {'answer': self.c['span'], 'in_scope': True, 'citation_refs': [0] if refs is None else refs, 'response_type': 'grounded_text', 'asset': asset, 'presentation': {'kind': 'markdown', 'sections': []}}

    def chat(self, question='What does this concept mean?', expected=200):
        return self.request('POST', '/v6/chat', {**self.base(), 'session_id': self.session, 'question': question, 'citations': [{'source_text_span': 'UNTRUSTED_BROWSER_SENTINEL'}]}, expected=expected)

    def item(self):
        return {'question': 'Which option identifies the property described in the supplied definition?', 'options': [self.c['name'], 'Alternative B', 'Alternative C'], 'correct_index': 0, 'explanation': self.c['span'], 'support_quote': self.c['span'], 'support_ref': 0, 'concept_id': self.cid, 'concept_name': self.c['name'], 'ka_id': self.ka, 'citations': self.engine.citations_for_node(self.cid), 'source': 'test_bank_mcq_v1'}

    def seed_item(self):
        self.db.put_record('test_item', f'mcq-v1::{self.ka}::{self.cid}', self.item())

    def start_run(self, **kwargs):
        return self.request('POST', '/test/runs/start', {'student_id': self.sid, 'ka_id': self.ka, **kwargs})['run_id']

    def start_item(self, run=None, expected=200):
        return self.request('POST', '/test/start', {**self.base(), 'run_id': run}, expected=expected)

    def submit(self, item, correct=True, selected=None, unsure=False, expected=200):
        option = next((x['id'] for x in item['question']['options'] if (x['text'] == self.c['name']) == correct))
        return self.request('POST', '/test/answer', {'student_id': self.sid, 'attempt_id': item['attempt_id'], 'selected_option': option if selected is None else selected, 'unsure': unsure}, expected=expected)

    def complete(self, run, expected=200):
        return self.request('POST', f'/test/runs/{run}/complete', {'student_id': self.sid}, expected=expected)

    def finish(self, expected=200):
        return self.request('POST', f'/v6/learning-sessions/{self.session}/finish', {'student_id': self.sid}, expected=expected)

    def no_key(self, public):
        self.check('server answer key hidden', any((k in json.dumps(public) for k in ('correct_index', 'correct_option', 'support_quote'))), False)

    def logs(self):
        if not cost_ledger.DB_PATH.exists():
            return []
        import sqlite3
        with sqlite3.connect(cost_ledger.DB_PATH) as con:
            con.row_factory = sqlite3.Row
            return [dict(r) for r in con.execute('select * from runs')]

def journey(c, v):
    c.start_session()
    c.queue.append({'format': 'explanation', 'explanation': c.c['span'], 'example': '', 'citation_refs': [0]})
    lesson = c.request('POST', '/tutor/explain', c.base())
    c.check('lesson source', lesson['citations'], c.engine.citations_for_node(c.cid))
    c.turn()
    c.queue.append(c.reply())
    answer = c.chat()
    c.check('server source used', answer['citations_used'], c.engine.citations_for_node(c.cid))
    c.check('browser evidence excluded', 'UNTRUSTED_BROWSER_SENTINEL' in json.dumps(c.model_calls), False)
    c.request('POST', f'/v6/learning-sessions/{c.session}/satisfaction', {'student_id': c.sid, 'event_id': 'fixture-rating', 'rating': 'good'})
    c.check('teaching/satisfaction no mastery', c.mastery_count(), 0)
    c.check('finish transition', c.finish()['status'], 'assessment_pending')
    c.seed_item()
    run = c.start_run(source_learning_session_id=c.session)
    c.check('linked transition', c.db.get_record('v6_learning_session', c.session)['status'], 'assessment_in_progress')
    item = c.start_item(run)
    c.no_key(item)
    calls = len(c.model_calls)
    result = c.submit(item)
    c.check('correct score', result['grading']['label'], 'correct')
    c.check('independent BKT', result['p_after'], 0.7609756097560976)
    c.check('rule version', c.db.dump_rows(c.sid)['mastery_log'][0]['rule_version'], 'bkt-ca1994-std-v1')
    final = c.complete(run)
    c.check('score', final['score'], 1.0)
    c.check('completed transition', c.db.get_record('v6_learning_session', c.session)['status'], 'completed')
    c.reopen()
    got = c.request('GET', f'/students/{c.sid}/test-runs/{run}')
    c.check('reopen result', got, final)
    c.check('persisted feedback', got['responses'][0]['feedback'], c.c['span'])
    conv = c.request('GET', f'/v6/learning-sessions/{c.session}/concepts/{c.cid}/conversation?student_id={c.sid}')
    c.check('transcript retained', conv['turn_count'], 2)
    c.check('one mastery event', c.mastery_count(), 1)
    rec = c.request('GET', f'/v6/students/{c.sid}/recommendations')
    c.check('recommendation policy recorded', 'policy_version' in rec, True)
    c.check('no scoring model', len(c.model_calls), calls)

def access(c, v):
    if v == 'noauth':
        anon = TestClient(student_app.app, base_url='https://testserver', raise_server_exceptions=False)
        c.clients.append(anon)
        c.request('GET', f'/students/{c.sid}/test-runs', client=anon, expected=401)
    elif v == 'csrf':
        for csrf in ('absent', 'wrong'):
            c.request('POST', '/v6/learning-sessions/start', {'student_id': c.sid}, csrf=csrf, expected=403)
        c.check('rejected writes absent', len(c.db.list_records('v6_learning_session')), 0)
        c.start_session()
    else:
        b = c.login('synthetic-B')
        if v == 'path':
            c.request('GET', '/students/synthetic-B/test-runs', expected=403)
        elif v == 'session':
            owned = c.request('POST', '/v6/learning-sessions/start', {'student_id': 'synthetic-B'}, client=b)
            r = c.request('POST', '/v6/learning-sessions/start', {'student_id': c.sid, 'session_id': owned['session_id']}, expected=None)
            c.check('foreign session is rejected', 400 <= r.status_code < 500, True)
            c.check('foreign session not disclosed', r.json().get('student_id') == 'synthetic-B', False)
        else:
            c.seed_item()
            item = c.request('POST', '/test/start', {**c.base(), 'student_id': 'synthetic-B'}, client=b)
            c.submit(item, expected=404)
            c.check('B mastery unchanged', c.db.all_mastery('synthetic-B'), {})
    c.check('A mastery unchanged', c.mastery_count(), 0)

def state(c, v):
    if v == 'incomplete':
        c.seed_item()
        run = c.start_run()
        c.start_item(run)
        c.complete(run, 409)
        c.check('incomplete score', c.db.get_record('test_run', run)['score'], None)
    else:
        c.start_session()
        if v == 'empty':
            c.finish(409)
            c.check('still learning', c.db.get_record('v6_learning_session', c.session)['status'], 'learning')
        else:
            c.turn()
            c.finish()
            before = c.db.get_record('v6_learning_session', c.session)
            c.request('POST', f'/v6/learning-sessions/{c.session}/turns', {**c.base(), 'question': 'late', 'answer': 'late'}, expected=409)
            c.check('frozen session', c.db.get_record('v6_learning_session', c.session), before)

def tutor(c, v):
    c.start_session()
    expected_calls = 0 if v == 'empty' else 3 if v == 'exhaust' else 1 if v == 'provider' else 2
    if v == 'empty':
        c.engine.empty = True
    elif v == 'json':
        c.queue.extend(['{invalid', c.reply()])
    elif v in ('refneg', 'refhigh'):
        c.queue.extend([c.reply([-1] if v == 'refneg' else [1]), c.reply()])
    elif v == 'exhaust':
        c.queue.extend([c.reply([]), c.reply([]), c.reply([])])
    elif v == 'provider':
        c.queue.append('HTTP500')
    elif v == 'asset':
        c.queue.extend([c.reply(), c.reply(asset={'type': 'code', 'title': 'Example', 'content': 'value = 1\nassert value == 1', 'provenance': 'generated_illustration'})])
    result = c.chat('Give me a small code example' if v == 'asset' else 'What does this concept mean?', expected=500 if v == 'provider' else 200)
    c.check('bounded model calls', len(c.model_calls), expected_calls)
    c.check('no teaching mastery', c.mastery_count(), 0)
    logs = [r for r in c.logs() if r['step'] == 'v6_conversation_call']
    c.check('all attempts logged', len(logs), expected_calls)
    if v == 'provider':
        c.check('error recorded', bool(logs[0]['error']), True)
        c.check('no successful turn', len(c.db.list_records('v6_conversation_turn')), 0)
    elif v in ('empty', 'exhaust'):
        c.check('safe result type', result['response_type'], 'insufficient_evidence' if v == 'empty' else 'repair_fallback')
    elif v == 'asset':
        c.check('required code asset present', bool(result.get('asset')), True)
        if result.get('asset'):
            c.check('asset labelled', result['asset']['provenance'], 'generated_illustration')
            c.check('asset persisted', c.db.list_records('v6_conversation_turn')[0]['payload']['asset'], result['asset'])
    else:
        c.check('valid final citations', result['citations_used'], c.engine.citations_for_node(c.cid))

def author(c, v):
    if v == 'protected':
        c.seed_item()
        parallel_forms.reserve_items(c.db, [c.item()])
        second = c.item()
        second['question'] = 'Which alternative describes this concept in the released fixture?'
        c.db.put_record('test_item', 'released-fixture', second)
        c.db.put_record('released_practice', c.cid, {'item_keys': ['released-fixture']})
        item = c.start_item()
        c.check('reserved excluded', item['question']['question'], second['question'])
        c.check('stored first', len(c.model_calls), 0)
        return
    if v == 'empty':
        c.engine.empty = True
    elif v == 'audit':
        original = cost_ledger._append_generation_event

        def fail(event):
            raise OSError('injected audit unavailable')
        cost_ledger._append_generation_event = fail
        c.undos.append(lambda: setattr(cost_ledger, '_append_generation_event', original))
    elif v == 'exhaust':
        item = c.item()
        item.pop('support_ref')
        item['support_quote'] = 'Fabricated quote not in evidence'
        c.queue.extend([item, item, item])
    else:
        c.queue.append(c.item())
    result = c.start_item(expected=200 if v == 'success' else 500 if v == 'audit' else 422)
    c.check('model calls', len(c.model_calls), 1 if v == 'success' else 3 if v == 'exhaust' else 0)
    c.check('no generation mastery', c.mastery_count(), 0)
    if v == 'success':
        c.no_key(result)
    else:
        c.check('no rejected item', len(c.db.list_records('test_item')), 0)
        c.check('no rejected attempt', len(c.db.list_records('test_attempt')), 0)
    if v != 'audit':
        events = [json.loads(r['request_json']) for r in c.logs() if r['category'] == 'MCQTrace']
        if not events:
            raise AssertionError('No generation trace')
        projection = cost_ledger.reconstruct_generation(events, events[0]['trace_id'])
        save(c.path / 'generation_projection.json', projection)
        c.check('trace complete', projection['trace_complete'], True)
        c.check('trace integrity', projection['integrity_ok'], True)
        if v == 'success':
            c.check('stored outcome', projection['status'], 'stored')
        if v == 'exhaust':
            c.check('validation rejections retained', sum((e['event_type'] == 'candidate_rejected' for e in events)), 3)

def grading(c, v):
    c.seed_item()
    run = c.start_run()
    item = c.start_item(run)
    if v in ('low', 'high'):
        c.submit(item, selected='-1' if v == 'low' else '3', expected=422)
        c.check('invalid no grade', c.mastery_count(), 0)
        c.check('result unset', c.db.get_record('test_attempt', item['attempt_id']).get('result'), None)
    elif v == 'wrong':
        r = c.submit(item, False)
        c.check('wrong score', r['grading']['label'], 'incorrect')
        c.check('independent incorrect BKT', r['p_after'], 0.33559322033898303)
        c.check('feedback', r['grading']['why'], c.c['span'])
        mis = c.request('GET', f'/v6/students/{c.sid}/misconceptions')
        c.check('misconception retained', len(mis['items']), 1)
        rec = c.request('GET', f'/v6/students/{c.sid}/recommendations')
        c.check('wrong-answer concept recommended', rec['items'][0]['concept_id'], c.cid)
        c.check('misconception route', rec['items'][0]['recommendation_type'], 'misconception')
        c.check('recommendation evidence', '1 incorrect answer(s)' in rec['items'][0]['evidence'], True)
    elif v == 'unsure':
        r = c.submit(item, unsure=True)
        c.check('unsure label', r['grading']['label'], 'unsure')
        c.check('no mastery event', c.mastery_count(), 0)
        from learner_model.bkt import get_mastery
        c.check('unchanged prior', get_mastery(c.sid, c.cid), 0.3)
        c.check('no misconception', c.db.list_records('v6_misconception'), [])
    elif v == 'reopen':
        r = c.submit(item)
        c.reopen()
        again = c.submit(item)
        c.check('identical replay', again, r)
        c.check('one grade', c.mastery_count(), 1)
    elif v == 'crash':
        original = c.db.put_record

        def fail(namespace, key, payload, **kw):
            if namespace == 'test_attempt' and payload.get('result') is not None:
                raise OSError('injected attempt persistence crash')
            return original(namespace, key, payload, **kw)
        c.db.put_record = fail
        c.submit(item, expected=500)
        save(c.path / 'after_injected_crash.json', c.snapshot())
        c.reopen()
        c.submit(item)
        c.check('at most one mastery after crash replay', c.mastery_count(), 1)
        c.check('at most one graded interaction', len(c.db.dump_rows(c.sid)['interactions']), 1)
    elif v == 'retake':
        c.submit(item)
        c.complete(run)
        r2 = c.start_run(retake_of=run)
        i2 = c.start_item(r2)
        c.submit(i2)
        c.check('new run', r2 != run, True)
        c.check('new attempt', i2['attempt_id'] != item['attempt_id'], True)
        c.check('two graded exposures', c.mastery_count(), 2)
        c.check('repeat marked', c.db.get_record('test_attempt', i2['attempt_id'])['repeat'], True)
        exposure = c.db.get_record('item_exposure', f'{c.sid}::{c.cid}')
        c.check('exposure count', next(iter(exposure['items'].values()))['count'], 2)
    else:
        gate = threading.Barrier(2)

        def submit():
            gate.wait()
            return c.submit(item)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(submit) for _ in range(2)]
            results = [f.result() for f in futures]
        c.check('concurrent equivalent', results[0], results[1])
        c.check('concurrent once', c.mastery_count(), 1)
    c.check('scoring never calls model', len(c.model_calls), 0)

def pretest(c, v):
    items = []
    for n in range(2):
        items.append({**c.item(), 'item_id': f'fixture-pre-{n}', 'human_reviews': [{'reviewer_id': 'synthetic-reviewer-1', 'decision': 'accept'}, {'reviewer_id': 'synthetic-reviewer-2', 'decision': 'accept'}], 'review_summary': {'independent_human_reviewers': 2, 'decision': 'accept', 'adjudicated': True}})
    assessment_forms.activate_form({'form_id': 'fixture-form', 'version': 'fixture-v1', 'kind': 'entry_pretest', 'status': 'locked', 'human_reviewed': True, 'items': items})
    opened = c.request('POST', '/assessments/start', {'student_id': c.sid})
    c.no_key(opened)
    answers = [{'item_id': i['item_id'], 'selected_option': next((o['id'] for o in i['options'] if o['text'] == c.c['name']))} for i in opened['items']]
    payload = {'student_id': c.sid, 'instance_id': opened['instance_id'], 'answers': answers}
    first = c.request('POST', '/assessments/submit', payload)
    c.reopen()
    second = c.request('POST', '/assessments/submit', payload)
    c.check('baseline replay', second, first)
    c.check('score correct', first['correct'], 2)
    c.check('single baseline', len(c.db.dump_rows(c.sid)['assessments']), 1)
    c.check('no practice mastery', c.mastery_count(), 0)
    c.check('completion saved', bool(c.db.get_record('assessment_completion', f'{c.sid}::entry_pretest')), True)

def boundary(c, v):
    p = float(v)
    c.db.log_mastery(student_id=c.sid, concept_id=c.cid, p_before=0.3, p_after=p, rule_version='fixture-setup')
    r = c.request('GET', f'/tutor/preview?student_id={c.sid}&ka_id={c.ka}')
    c.check('independent threshold selection', r.get('concept_id'), c.cid if p < 0.95 else None)
    c.check('no model on preview', len(c.model_calls), 0)
results = []
for spec in contract['cases']:
    c = None
    error = None
    status = 'passed'
    start = time.perf_counter()
    try:
        c = Case(spec)
        globals()[spec['family']](c, spec['variant'])
        if c.queue and all((x['passed'] for x in c.checks)):
            raise HarnessError('Unused mock responses: case did not consume its script')
        if any((not x['passed'] for x in c.checks)):
            status = 'failed'
    except AssertionError as exc:
        status = 'failed'
        error = traceback.format_exc()
    except Exception as exc:
        status = 'harness_error'
        error = traceback.format_exc()
    finally:
        result = {'case_id': spec['id'], 'requirements': spec['requirements'], 'status': status, 'error': error, 'elapsed_seconds': round(time.perf_counter() - start, 4), 'checks': c.checks if c else []}
        if c:
            save(c.path / 'trace.json', {'http': c.http, 'mock_model_calls': c.model_calls, 'graph_calls': c.graph_calls})
            save(c.path / 'state_before.json', c.initial)
            save(c.path / 'state_after.json', c.snapshot())
            save(c.path / 'logs.json', c.logs())
            save(c.path / 'result.json', result)
            for undo in c.undos:
                undo()
            for cl in c.clients:
                cl.close()
            c.db.conn.close()
        results.append(result)
        save(RUN / 'results.json', results)
        print(spec['id'], status, flush=True)
after = source_manifest()
save(RUN / 'END.json', {'source_unchanged': before == after, 'changed_sources': [p for p in before if before[p] != after.get(p)], 'network_and_path_violations': guard_events, 'counts': {s: sum((r['status'] == s for r in results)) for s in ('passed', 'failed', 'harness_error')}, 'actual_external_model_calls': 0, 'actual_external_cost_usd': 0, 'note': 'SDK usage and cost ledger inside cases are synthetic fixture telemetry, not paid usage.'})
print('ARTIFACTS', RUN, flush=True)

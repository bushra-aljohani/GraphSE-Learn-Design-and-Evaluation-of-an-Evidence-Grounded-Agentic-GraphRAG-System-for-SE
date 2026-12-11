from contextlib import contextmanager
import psycopg2.errors
from learner_model.db import PostgresDB, SQLiteDB

def test_participant_label_is_admin_metadata_and_not_in_student_dump(tmp_path):
    db = SQLiteDB(tmp_path / 'labels.db')
    db.upsert_student('study-1', 'provisioned', 'control')
    db.set_participant_label('study-1', 'S01')
    assert db.list_students()[0]['study_label'] == 'S01'
    assert 'study_label' not in db.dump_rows('study-1')['students'][0]

def test_postgres_student_list_survives_missing_optional_label_table():

    class Cursor:

        def __init__(self, missing):
            self.missing = missing

        def execute(self, sql, params=None):
            if self.missing and 'participant_labels' in sql:
                raise psycopg2.errors.UndefinedTable('participant_labels is absent')

        def fetchall(self):
            return [{'student_id': 'study-1', 'created_at': '2026-01-01'}]
    db = PostgresDB.__new__(PostgresDB)
    calls = iter((True, False))

    @contextmanager
    def cursor(**_kwargs):
        yield Cursor(next(calls))
    db._cursor = cursor
    assert db.list_students() == [{'student_id': 'study-1', 'created_at': '2026-01-01', 'study_label': None}]

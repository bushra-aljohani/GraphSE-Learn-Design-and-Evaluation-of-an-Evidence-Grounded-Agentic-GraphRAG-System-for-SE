"""STUDENT_DB_PATH forces a local SQLite file, even when DATABASE_URL/SUPABASE_* are present (for
example loaded from .env), and is refused in production. No network connection is attempted."""
import pytest
from learner_model import db as db_module

def test_student_db_path_wins_over_remote_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, '_db_singleton', None)
    monkeypatch.setenv('DATABASE_URL', 'postgresql://user:[REDACTED_CONTACT]:5432/db')
    monkeypatch.setenv('SUPABASE_URL', 'https://remote.invalid')
    monkeypatch.setenv('SUPABASE_KEY', 'not-a-key')
    monkeypatch.delenv('APP_ENV', raising=False)
    monkeypatch.setenv('STUDENT_DB_PATH', str(tmp_path / 'demo.db'))
    db = db_module.get_db()
    assert isinstance(db, db_module.SQLiteDB) and (tmp_path / 'demo.db').exists()
    db.conn.close()

def test_student_db_path_is_refused_in_production(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, '_db_singleton', None)
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.setenv('STUDENT_DB_PATH', str(tmp_path / 'demo.db'))
    with pytest.raises(db_module.ProductionBackendRequired, match='not allowed with APP_ENV=production'):
        db_module.get_db()

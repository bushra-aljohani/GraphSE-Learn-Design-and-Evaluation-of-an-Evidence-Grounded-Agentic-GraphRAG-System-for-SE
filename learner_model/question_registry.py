"""Reserve normalized stems in one partition; exact duplicates cannot cross it.

Concepts deliberately overlap: testing learned concepts is expected. This is
item/stem separation, not semantic paraphrase detection or a validated exam.
"""
import hashlib
import re
import unicodedata

def stem_key(question: str) -> str:
    normalized = re.sub('[^\\w]+', ' ', unicodedata.normalize('NFKC', question).casefold()).strip()
    return hashlib.sha256(normalized.encode()).hexdigest()

def reserve(db, question: str, partition: str) -> bool:
    key = stem_key(question)
    db.put_record('question_partition', key, {'partition': partition})
    return db.get_record('question_partition', key)['partition'] == partition

def register_historical_formative(db):
    for student in db.list_students():
        for row in db.dump_rows(student['student_id'])['interactions']:
            if row.get('question'):
                reserve(db, row['question'], 'formative')

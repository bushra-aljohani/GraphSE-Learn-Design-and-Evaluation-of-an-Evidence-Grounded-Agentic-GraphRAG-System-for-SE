"""Read-only session transcripts. Missing historic feedback stays missing."""

def visible_sessions(db, student_id: str) -> list[dict]:
    """Return sessions with real study activity and repair old v6 summaries.

    Older student6 builds created a session at login and did not mirror v6
    conversation concepts into the shared sessions row. Genuine empty login
    rows stay in the research store but are hidden from the learner's History.
    """
    sessions = db.list_sessions(student_id)
    rows = db.dump_rows(student_id)
    concepts_by_session: dict[str, list[str]] = {}
    for table in ('interactions', 'followups'):
        for event in rows.get(table, []):
            sid = event.get('session_id')
            concept_id = event.get('concept_id')
            if sid and concept_id and (concept_id not in concepts_by_session.setdefault(sid, [])):
                concepts_by_session[sid].append(concept_id)
    for event in db.list_study_events(student_id):
        sid = event.get('session_id')
        concept_id = event.get('concept_id')
        if sid and concept_id and (concept_id not in concepts_by_session.setdefault(sid, [])):
            concepts_by_session[sid].append(concept_id)
    visible = []
    for session in sessions:
        sid = session['session_id']
        covered = list(session.get('concepts_covered') or [])
        v6_session = db.get_record('v6_learning_session', sid)
        if v6_session and v6_session.get('student_id') == student_id:
            for concept in v6_session.get('concepts', []):
                concept_id = concept.get('concept_id')
                if concept_id and concept_id not in covered:
                    covered.append(concept_id)
        for concept_id in concepts_by_session.get(sid, []):
            if concept_id not in covered:
                covered.append(concept_id)
        if not covered and (not session.get('followups_count')):
            continue
        visible.append({**session, 'concepts_covered': covered})
    return visible

def session_transcript(db, student_id: str, session_id: str) -> dict | None:
    session = next((s for s in db.list_sessions(student_id) if s['session_id'] == session_id), None)
    if session is None:
        return None
    rows = db.dump_rows(student_id)
    events = []
    for kind, table in (('interaction', 'interactions'), ('followup', 'followups')):
        for row in rows.get(table, []):
            if row.get('session_id') == session_id:
                events.append({**row, 'kind': kind})
    v6_session = db.get_record('v6_learning_session', session_id)
    if v6_session and v6_session.get('student_id') == student_id:
        for turn_id in v6_session.get('conversation_turn_ids', []):
            turn = db.get_record('v6_conversation_turn', turn_id)
            if not turn or turn.get('student_id') != student_id or turn.get('session_id') != session_id:
                continue
            events.append({'id': turn['turn_id'], 'ts': turn['created_at'], 'kind': 'followup', 'mode': 'learn', 'concept_id': turn.get('concept_id'), 'concept_name': turn.get('concept_name'), 'question': turn.get('question'), 'answer': turn.get('answer')})
    events.sort(key=lambda r: (r['ts'], r['id'], r['kind']))
    return {'session': session, 'events': events, 'study_events': db.list_study_events(student_id, session_id=session_id)}

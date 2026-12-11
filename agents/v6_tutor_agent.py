"""Student v6 conversational tutor with scoped memory and evidence boundaries."""
from __future__ import annotations
import hashlib
import json
import os
import re
import time
from difflib import SequenceMatcher
from eval.cost_ledger import log_run
MODEL = os.environ.get('EXTRACTOR_MODEL', 'gpt-4o-2024-08-06')
ARABIC_RE = re.compile('[\\u0600-\\u06ff]')
SYSTEM = 'You are a Software Engineering tutor for one current concept.\n\nObey every resolved request dimension supplied by the application: action, target, language, output_format,\nand modifiers. A compound request must satisfy all dimensions.\nChanging language must preserve the action and target. Learner level changes vocabulary and depth only.\nNever let it override an explicit request. Do not append reflective questions to simplifications,\ntranslations, comparisons, walkthroughs, probes, or explanations of a code choice.\n\nActions:\n- simplify: use visibly simpler words, short sentences, and one concrete analogy; do not restart the lesson.\n- repair: the learner is confused about the resolved target. Do not repeat the prior response. Change the\n  teaching approach: define prerequisite words, use a tiny concrete example, or break the idea into steps.\n  Put the complete repaired explanation in answer with presentation.kind=markdown. You may end with one\n  focused clarification question when useful.\n- meta: answer identity, role, or capability questions accurately and briefly. You are the GraphSE-Learn\n  software-engineering tutor. Preserve the active concept and session. Meta answers need no citation.\n- compare: distinguish the requested concepts precisely with short named sections.\n- create_example: create one small focused illustration, normally at most 15 code lines. Label placeholder\n  bodies as illustrative stubs. Explain what the model represents, what can be examined before implementation,\n  and its simplifying assumptions.\n- walkthrough: explain the EXACT CURRENT ASSET without rewriting it. Return one step for every nonblank\n  physical code line using the supplied line numbers. Blank lines therefore create number gaps.\n- probe_example and explain_choice: reason about the exact current asset without replacing it.\n- translate: preserve the resolved target and prior teaching action while changing language.\n- transform_asset: transform the EXACT CURRENT ASSET into the requested output_format while preserving its\n  meaning. For diagram return one valid Mermaid flowchart asset using ordinary nodes and edges only. Put\n  annotations inside nodes; do not use sequence-diagram notes or `note right of` in a flowchart. For table\n  return one Markdown table asset.\n- explain_step: explain only the requested step from the current asset; do not replace or reattach it.\n  Call it a step in the generated illustration, not an official concept workflow unless evidence says so.\n  For a Markdown table, count data rows only: ignore the header and separator row. Explain the meaning of\n  that row, never the Markdown punctuation or table formatting.\n- recall_asset: this is resolved by the application; do not generate a replacement.\n\nModifiers:\n- another means a genuinely new scenario, not a paraphrase of the old one.\n- simpler means fewer steps, less detail, and fewer unexplained terms than the prior asset.\n\nBranch coverage checks decision outcomes; statement coverage checks executed statements; path coverage\nconcerns complete execution paths. Never say 100% branch coverage guarantees all execution paths.\nBuild tools run commands according to configured rules and declared dependencies. A changed prerequisite\ncan trigger rebuilding its target. Do not imply that a build tool discovers every dependency automatically.\n\nUse numbered SWEBOK excerpts only for source claims. Citation presence is not proof of correctness. Keep\nsource-supported claims separate from generated teaching illustrations. Never imply generated code or its\nwalkthrough appears in SWEBOK. Call a graph relationship validated only when a supplied edge has the exact\nrelationship type; a teaching comparison is not automatically a validated contrasts_with relationship.\n\nMisconception detection: set misconception only when the CURRENT student message asserts or applies a\nspecific false belief. A request for explanation, uncertainty, confusion, or a question is not itself a\nmisconception. Describe the student\'s claim and its source-supported correction. Use one label from:\nconcept_confusion, incomplete_definition, reversed_relationship, overgeneralization,\nincorrect_application, terminology_confusion, irrelevant_reasoning, insufficient_evidence.\n\nReturn JSON only:\n{"answer":"concise fallback prose","in_scope":true,"citation_refs":[0],\n "response_type":"grounded_text","presentation":{"kind":"markdown|comparison|walkthrough","sections":[]},\n "asset":null,"misconception":null}\nWhen supported, misconception is {"label":"...","student_claim":"...","correction":"...",\n"confused_with":null,"confidence":0.0}. Confidence must be 0-1.\nComparison sections contain {"title":"...","body":"..."}. Walkthrough sections contain\n{"title":"...","steps":[{"line_number":1,"explanation":"..."}]}. Do not repeat asset code in answer.\nFor walkthrough/probe/explain_choice/translate/explain_step, asset is null. An asset may only be\n{"type":"code|mermaid|scenario|table","title":"...","content":"...","provenance":"generated_illustration"}.\nNarrative examples use scenario, never code or fenced Markdown. Mermaid content contains syntax only, begins\nwith flowchart, and has no code fence. A table asset contains a Markdown table. Invented scenarios and their\nsteps are teaching illustrations, not an official procedure unless the excerpts explicitly establish that.'

def classify_intent(question):
    return classify_request(question).get('action')

def classify_request(question, focus=None):
    value = question.lower().strip()
    focus = focus or {}
    has_arabic = bool(ARABIC_RE.search(question))
    asks_for_arabic = any((x in value for x in ('in arabic', 'to arabic', 'بالعربي', 'بالعربية')))
    translation = asks_for_arabic or 'translate' in value or 'ترجم' in value
    language = 'ar' if has_arabic or asks_for_arabic else 'en'
    simpler = 'simpl' in value or any((x in value for x in ('easier', 'plain language', 'أبسط', 'ابسط', 'بسيط جدا', 'بسّط', 'بسط')))
    another = bool(re.search('\\b(?:another|different|other)\\b', value)) or any((x in value for x in ('اخر', 'آخر', 'أخر', 'اخرى', 'أخرى', 'ثاني')))
    wants_diagram = any((x in value for x in ('flowchart', 'flow chart', 'diagram', 'visual map', 'مخطط', 'رسم توضيحي')))
    wants_table = bool(re.search('\\btable\\b', value)) or 'جدول' in value
    wants_code = bool(re.search('\\bcode\\b|\\bprogram\\b', value)) or 'كود' in value
    output_format = 'diagram' if wants_diagram else 'table' if wants_table else 'code' if wants_code else 'prose'
    recall = any((x in value for x in ('go back', 'return to', 'show the previous', 'previous diagram', 'ارجع', 'رجع', 'المخطط السابق'))) and (wants_diagram or 'previous diagram' in value or 'المخطط' in value)
    step_match = re.search('(?:step|line)\\s*(\\d+|one|two|three|second)|\\u0627\\u0644\\u062e\\u0637\\u0648\\u0629\\s*(?:\\u0631\\u0642\\u0645\\s*)?(\\u0627\\u0644\\u0623\\u0648\\u0644\\u0649|\\u0627\\u0644\\u0627\\u0648\\u0644\\u0649|\\u0627\\u0644\\u062b\\u0627\\u0646\\u064a\\u0629|\\u0627\\u0644\\u062b\\u0627\\u0644\\u062b\\u0629|\\d+)', value)
    step_number = None
    if step_match:
        token = next((x for x in step_match.groups() if x), '')
        step_number = {'one': 1, 'two': 2, 'second': 2, 'three': 3, 'الأولى': 1, 'الاولى': 1, 'الثانية': 2, 'الثالثة': 3}.get(token)
        if step_number is None and token.isdigit():
            step_number = int(token)
    confusion = bool(re.search("\\b(?:i (?:still )?(?:do not|don't|cannot|can't) understand|still (?:not clear|confus(?:ed|ing))|not clear|unclear|confus(?:ed|ing)|does(?:n't| not) make sense|i(?:'m| am) lost)\\b", value)) or any((x in value for x in ('ما فهمت', 'مش فاهم', 'مو واضح', 'غير واضح', 'ما استوعبت', 'مربك', 'ملخبط')))
    identity = bool(re.search('\\b(?:who|what) are you\\b|\\bidentify yourself\\b', value)) or any((x in value for x in ('من انت', 'من أنت', 'مين انت', 'مين أنت')))
    capabilities = bool(re.search('\\b(?:what can you do|how can you help|what do you help with)\\b', value)) or any((x in value for x in ('ماذا تستطيع', 'وش تقدر', 'كيف تساعد')))
    arabic_explain = has_arabic and any((x in value for x in ('اشرح', 'وضح', 'فهمني')))
    example = bool(re.search('\\bexample\\b', value)) or 'مثال' in value
    transform_word = any((x in value for x in ('make', 'turn', 'convert', 'show that as', 'حول', 'حوّل', 'اجعل')))
    if identity or capabilities:
        action = 'meta'
        target = 'capabilities' if capabilities else 'tutor_role'
    elif recall:
        action = 'recall_asset'
        target = 'previous_asset'
    elif step_number:
        action = 'explain_step'
        target = 'current_asset'
    elif (wants_diagram or wants_table) and (focus.get('asset_id') or transform_word):
        action = 'transform_asset'
        target = 'current_asset'
    elif confusion:
        action = 'repair'
        target = focus.get('target') or ('current_asset' if focus.get('asset_id') else 'previous_response')
    elif translation:
        action = focus.get('action', 'translate')
        target = focus.get('target', 'previous_response')
    elif 'line by line' in value or 'each line' in value or 'those lines' in value or ('سطر' in value):
        action = 'walkthrough'
        target = 'current_asset'
    elif re.search('what happens|input is|input =|if .* zero', value):
        action = 'probe_example'
        target = 'current_asset'
    elif value.startswith('why') or 'why did you' in value:
        action = 'explain_choice'
        target = 'current_asset'
    elif example or wants_code or wants_diagram or wants_table:
        action = 'create_example'
        target = 'current_concept'
    elif simpler:
        action = 'simplify'
        target = 'condition' if 'condition' in value or 'شرط' in value else focus.get('target', 'previous_response')
    elif 'compar' in value or 'contrast' in value or 'difference' in value or ('different from' in value) or ('قارن' in value):
        action = 'compare'
        target = 'comparison'
    elif arabic_explain:
        action = 'explain'
        target = 'current_concept'
    else:
        action = 'explain'
        target = 'current_concept'
    return {'action': action, 'target': target, 'language': language, 'output_format': output_format, 'modifiers': {'simpler': simpler, 'another': another}, 'step_number': step_number, 'confusion_only': confusion}

def _coverage_conflation(text):
    units = re.split('(?<=[.!?])\\s+|\\n+', text.lower())
    return any(('branch coverage' in unit and any((p in unit for p in ('all possible execution paths', 'every possible execution path', 'all paths have been tested', 'every path has been tested', 'ensures each possible path'))) for unit in units))

def _asset_id(asset):
    if not asset:
        return None
    return asset.get('asset_id') or 'asset_' + hashlib.sha256(asset.get('content', '').encode()).hexdigest()[:12]

def _strip_duplicate_asset(answer, asset):
    """Remove only a fenced block whose decoded contents exactly match the asset."""
    expected = asset.get('content', '').strip().replace('\r\n', '\n') if asset else ''
    if not expected:
        return answer

    def replace(match):
        candidate = match.group(1).strip().replace('\r\n', '\n')
        return '' if candidate == expected else match.group(0)
    return re.sub('```(?:[\\w.+-]+)?\\s*\\n([\\s\\S]*?)```', replace, answer or '').strip()

def _clean_answer(answer, asset=None, language='en'):
    answer = re.sub('\\s*\\[(?:\\d+(?:\\s*,\\s*\\d+)*)\\]', '', answer or '').strip()
    answer = _strip_duplicate_asset(answer, asset)
    if asset:
        plain = re.sub('[*_#`]', '', asset.get('content', '')).strip()
        prose = re.sub('[*_#`]', '', answer).strip()
        if plain and (plain in prose or SequenceMatcher(None, plain.lower(), prose.lower()).ratio() > 0.72):
            answer = 'إليك المثال التعليمي المطلوب.' if language == 'ar' else 'Here is the requested teaching illustration.'
    return answer

def _valid_mermaid(content):
    value = (content or '').strip()
    if not re.match('^(?:flowchart|graph)\\s+(?:TD|TB|BT|LR|RL)\\b', value, re.I):
        return False
    if '```' in value or not re.search('-->|---|-.->|==>', value):
        return False
    if re.search('\\b(?:click|javascript:|<script|note\\s+(?:right|left|over)\\s+of)\\b', value, re.I):
        return False
    return value.count('[') == value.count(']') and value.count('(') == value.count(')')

def _valid_table(content):
    lines = [line.strip() for line in (content or '').splitlines() if line.strip()]
    return len(lines) >= 2 and '|' in lines[0] and bool(re.match('^\\|?\\s*:?-+', lines[1]))

def _canonicalize_presentation(result, action, current_asset):
    presentation = result.get('presentation') if isinstance(result.get('presentation'), dict) else None
    if action == 'meta':
        return {'kind': 'markdown', 'sections': []}
    if action != 'walkthrough' or not current_asset:
        return presentation or {'kind': 'markdown', 'sections': []}
    source = current_asset.get('content', '').splitlines()
    sections = []
    seen = set()
    for raw in (presentation or {}).get('sections', []):
        steps = []
        for item in raw.get('steps', []):
            try:
                number = int(item.get('line_number'))
            except (TypeError, ValueError):
                continue
            if 1 <= number <= len(source) and source[number - 1].strip() and (number not in seen):
                seen.add(number)
                steps.append({'line_number': number, 'code': source[number - 1], 'explanation': str(item.get('explanation', '')).strip()})
        if steps:
            sections.append({'title': raw.get('title') or 'Code walkthrough', 'steps': steps})
    missing = [n for n, line in enumerate(source, 1) if line.strip() and n not in seen]
    if missing:
        sections.append({'title': 'Remaining lines', 'steps': [{'line_number': n, 'code': source[n - 1], 'explanation': ''} for n in missing]})
    return {'kind': 'walkthrough', 'asset_id': _asset_id(current_asset), 'sections': sections}

def _visible_text(result):
    chunks = [str(result.get('answer', '') or '')]
    for section in (result.get('presentation') or {}).get('sections', []):
        chunks.extend((str(section.get('title', '') or ''), str(section.get('body', '') or '')))
        for step in section.get('steps', []):
            chunks.append(str(step.get('explanation', '') or ''))
    return '\n'.join((x for x in chunks if x)).strip()

def _prior_visible_text(history, focus):
    value = {'answer': (focus or {}).get('response_excerpt', ''), 'presentation': (focus or {}).get('presentation') or {}}
    return _visible_text(value) or next((x.get('content', '') for x in reversed(history) if x.get('role') == 'tutor'), '')

def _quality_problem(result, action, history, current_asset, concept_name='', focus=None, request=None):
    answer = _visible_text(result)
    request = request or {}
    output_format = request.get('output_format', 'prose')
    modifiers = request.get('modifiers') or {}
    asset = result.get('asset') or {}
    if output_format == 'code' and (asset.get('type') != 'code' or not isinstance(asset.get('content'), str) or (not asset['content'].strip())):
        return 'The requested deliverable is code. Return a non-empty code asset containing the requested teaching example.'
    if output_format == 'diagram' and (asset.get('type') != 'mermaid' or not _valid_mermaid(asset.get('content'))):
        return 'The requested deliverable is a diagram. Return a valid Mermaid flowchart asset with syntax only and do not repeat prose from the previous asset.'
    if output_format == 'table' and (asset.get('type') != 'table' or not _valid_table(asset.get('content'))):
        return 'The requested deliverable is a table. Return a table asset containing one valid Markdown table.'
    if action == 'transform_asset' and asset:
        label = (asset.get('title', '') + ' ' + result.get('answer', '')).lower()
        if not any((word in label for word in ('illustration', 'scenario', 'example', 'teaching', 'مثال', 'توضيحي'))):
            return "Label this as an illustrative scenario, not as the concept's official process or procedure. Preserve the current asset rather than inventing a generic workflow."
    if action == 'explain_step' and current_asset and (current_asset.get('type') == 'table'):
        lowered = answer.lower()
        if any((term in lowered for term in ('separator', 'markdown', 'header and', 'formatting', 'خط فاصل', 'تنسيق', 'عناوين الجدول'))):
            return 'Explain the requested table data row and its conceptual meaning. Ignore the Markdown header and separator; never describe table syntax as a learning step.'
    if modifiers.get('another') and current_asset and asset and (_asset_id(asset) == _asset_id(current_asset)):
        return 'Create a genuinely different example; do not return the current asset again.'
    if modifiers.get('simpler') and current_asset and asset:
        old_words = len(re.findall('\\w+', current_asset.get('content', '')))
        new_words = len(re.findall('\\w+', asset.get('content', '')))
        sentence_count = len([x for x in re.split('[.!?\\u061f]+', asset.get('content', '')) if x.strip()])
        not_simpler = old_words > 25 and new_words >= old_words or (old_words <= 25 and new_words > 22)
        if old_words and (not_simpler or new_words > 45 or sentence_count > 3):
            return 'Make the new example substantially simpler: at most three short sentences or steps, under 45 words, and fewer details and unexplained terms than the current example.'
    if action in {'explain', 'simplify', 'compare', 'repair'} and (not result.get('citation_refs')):
        return 'Use the supplied SWEBOK evidence for factual software-engineering claims and include the supporting citation_refs.'
    if action in {'simplify', 'repair'}:
        previous = _prior_visible_text(history, focus)
        if previous and SequenceMatcher(None, previous.lower(), answer.lower()).ratio() > 0.62:
            return 'Rewrite with substantially simpler wording, shorter sentences, and a concrete analogy.'
    if action == 'explain' and (focus or {}).get('action') == 'explain':
        previous = _prior_visible_text(history, focus)
        if previous and SequenceMatcher(None, previous.lower(), answer.lower()).ratio() > 0.72:
            return 'The learner asked for an explanation again. Add a different concrete angle, example, or breakdown instead of repeating the prior explanation.'
    if action == 'repair' and len(answer.split()) < 30:
        return 'Repair the confusion with a small concrete example or short numbered steps; do not restate the prior answer.'
    if action == 'walkthrough' and current_asset:
        expected = {n for n, line in enumerate(current_asset.get('content', '').splitlines(), 1) if line.strip()}
        actual = set()
        for section in (result.get('presentation') or {}).get('sections', []):
            for step in section.get('steps', []):
                try:
                    actual.add(int(step.get('line_number')))
                except (TypeError, ValueError):
                    pass
        missing = sorted(expected - actual)
        if missing:
            return f'Return a walkthrough step for these physical line numbers: {missing}. Preserve blank-line gaps.'
    if action in {'create_example', 'transform_asset'}:
        if asset.get('type') == 'code' and len(asset.get('content', '').splitlines()) > 15:
            return 'Create a smaller introductory example with at most 15 physical code lines while preserving the concept.'
    if action == 'create_example' and any((w in concept_name.lower() for w in ('coverage', 'testing', 'test'))):
        if asset.get('type') == 'code' and 'assert' not in asset.get('content', ''):
            return 'Use executable assert statements for expected results rather than print-only checks.'
    return None

def _parse(raw, citations, current_asset, request):
    action = request['action']
    try:
        result = json.loads(raw)
    except Exception:
        return {'answer': 'The tutor response could not be read.', 'in_scope': False, 'citation_refs': [], 'response_type': 'technical_error', 'intent': action, 'action': action, 'target': request['target'], 'language': request['language'], 'asset': None, 'presentation': {'kind': 'markdown', 'sections': []}}
    refs = [i for i in result.get('citation_refs', []) if isinstance(i, int) and 0 <= i < len(citations)]
    result.update({'citation_refs': refs, 'citations_used': [citations[i] for i in refs], 'intent': action, 'action': action, 'target': request['target'], 'language': request['language']})
    asset = result.get('asset')
    if asset and (not isinstance(asset, dict) or asset.get('provenance') != 'generated_illustration' or asset.get('type') not in {'code', 'mermaid', 'scenario', 'table'}):
        asset = None
    if asset:
        if asset.get('type') == 'mermaid':
            content = str(asset.get('content', '')).strip()
            content = re.sub('^flowchart\\s*(?=\\r?\\n)', 'flowchart TD', content, flags=re.I)
            asset = {**asset, 'content': content}
        asset = {**asset, 'asset_id': _asset_id(asset)}
    if action in {'walkthrough', 'probe_example', 'explain_choice', 'translate', 'repair', 'meta', 'explain_step'}:
        asset = None
    result['answer'] = _clean_answer(result.get('answer', ''), asset, request.get('language', 'en'))
    result['asset'] = asset
    result['presentation'] = _canonicalize_presentation(result, action, current_asset)
    misconception = result.get('misconception')
    allowed = {'concept_confusion', 'incomplete_definition', 'reversed_relationship', 'overgeneralization', 'incorrect_application', 'terminology_confusion', 'irrelevant_reasoning', 'insufficient_evidence'}
    try:
        confidence = float((misconception or {}).get('confidence', 0))
    except (TypeError, ValueError):
        confidence = 0
    if not isinstance(misconception, dict) or misconception.get('label') not in allowed or (not misconception.get('student_claim')) or (not misconception.get('correction')) or (not refs) or (confidence < 0.7):
        misconception = None
    else:
        misconception = {'label': misconception['label'], 'student_claim': str(misconception['student_claim']), 'correction': str(misconception['correction']), 'confused_with': misconception.get('confused_with'), 'confidence': min(1.0, confidence)}
    if action in {'repair', 'meta'}:
        misconception = None
    result['misconception'] = misconception
    result.setdefault('response_type', 'generated_illustration' if asset else 'grounded_text')
    result['in_scope'] = bool(result.get('in_scope')) and (action == 'meta' or bool(refs or asset or current_asset))
    return result

def _fallback(request, citations):
    if request['action'] == 'meta':
        answer = 'أنا مدرس GraphSE-Learn لمساعدتك على فهم مفاهيم هندسة البرمجيات وشرح الأمثلة والمقارنة بينها. سأُبقي موضوعك وجلسة تعلمك الحالية كما هما.' if request['language'] == 'ar' else 'I’m the GraphSE-Learn software-engineering tutor. I help explain concepts, compare ideas, and walk through examples while keeping your current concept and learning session active.'
    else:
        source = (citations[0].get('source_text_span', '') if citations else '').strip()
        answer = f'خلّنا نبدأ بطريقة مختلفة. الفكرة الأساسية من المصدر هي: {source} أي جزء غير واضح: المصطلح، أم القاعدة، أم المثال؟' if request['language'] == 'ar' else f'Let’s restart with one small piece. The source says: {source} Which part is unclear: the term, the rule, or an example?'
    refs = [] if request['action'] == 'meta' else [0] if citations else []
    return {'answer': answer, 'in_scope': True, 'citation_refs': refs, 'citations_used': [citations[i] for i in refs], 'response_type': 'conversational' if request['action'] == 'meta' else 'repair_fallback', 'intent': request['action'], 'action': request['action'], 'target': request['target'], 'language': request['language'], 'asset': None, 'misconception': None, 'presentation': {'kind': 'markdown', 'sections': []}}

def _flatten_repair(result):
    """Move a newly generated repair into the one surface the browser will render."""
    if result.get('action') != 'repair':
        return result
    parts = []
    if result.get('answer'):
        parts.append(str(result['answer']).strip())
    for section in (result.get('presentation') or {}).get('sections', []):
        title = str(section.get('title', '') or '').strip()
        body = str(section.get('body', '') or '').strip()
        if title:
            parts.append(f'### {title}')
        if body:
            parts.append(body)
        for step in section.get('steps', []):
            explanation = str(step.get('explanation', '') or '').strip()
            if explanation:
                parts.append(explanation)
    result['answer'] = '\n\n'.join(parts)
    result['presentation'] = {'kind': 'markdown', 'sections': []}
    return result

def answer(student_id, concept_id, concept_name, citations, question, learner_level, history=None, current_asset=None, graph_context=None, focus=None, asset_history=None):
    history = history or []
    focus = focus or {}
    request = classify_request(question, focus)
    action = request['action']
    graph_context = graph_context or {'relationships': []}
    asset_history = asset_history or ([] if current_asset is None else [current_asset])
    if action == 'recall_asset':
        wanted = 'mermaid' if request.get('output_format') == 'diagram' else request.get('output_format')
        recalled = next((asset for asset in reversed(asset_history) if asset.get('type') == wanted), None)
        if recalled:
            answer_text = 'هذا هو المخطط السابق.' if request['language'] == 'ar' else 'Here is the previous diagram.'
            return {'answer': answer_text, 'in_scope': True, 'citation_refs': [], 'citations_used': [], 'response_type': 'generated_illustration', 'intent': action, 'action': action, 'target': 'previous_asset', 'language': request['language'], 'asset': recalled, 'presentation': {'kind': 'markdown', 'sections': []}, 'misconception': None, 'model': MODEL, 'focus': {'action': action, 'target': 'previous_asset', 'language': request['language'], 'output_format': request['output_format'], 'asset_id': _asset_id(recalled), 'response_excerpt': answer_text, 'presentation': {'kind': 'markdown', 'sections': []}}}
    if action != 'meta' and (not citations) and (not current_asset):
        return {'answer': 'I do not have source evidence or a prior example for this concept yet.', 'in_scope': False, 'citation_refs': [], 'citations_used': [], 'response_type': 'insufficient_evidence', 'intent': action, 'action': action, 'target': request['target'], 'language': request['language'], 'asset': None, 'presentation': {'kind': 'markdown', 'sections': []}, 'model': MODEL}
    excerpts = '\n'.join((f"[{i}] p.{x.get('page')}: {x.get('source_text_span', '')}" for i, x in enumerate(citations)))
    numbered = [{'line_number': n, 'code': line} for n, line in enumerate((current_asset or {}).get('content', '').splitlines(), 1)]
    prompt = f"Concept: {concept_name}\nLearner level: {learner_level}\nResolved request: {json.dumps(request, ensure_ascii=False)}\nCurrent focus: {json.dumps(focus, ensure_ascii=False)}\nCurrent exact asset: {(json.dumps(current_asset, ensure_ascii=False) if current_asset else 'null')}\nRecent assets (oldest to newest): {json.dumps(asset_history[-6:], ensure_ascii=False)}\nPhysical code lines (including blanks): {json.dumps(numbered, ensure_ascii=False)}\nGraph evidence: {json.dumps(graph_context, ensure_ascii=False)}\nCurrent question: {question}\n\nSWEBOK excerpts:\n{excerpts}"
    messages = [{'role': 'system', 'content': SYSTEM}] + [{'role': 'assistant' if x.get('role') == 'tutor' else 'user', 'content': x.get('content', '')} for x in history[-16:]] + [{'role': 'user', 'content': prompt}]
    from openai import OpenAI
    client = OpenAI(api_key=os.environ['OPENAI_API_KEY'])
    result = None
    problem = None
    for attempt in range(3):
        started = time.time()
        error = None
        response = None
        raw = ''
        try:
            response = client.chat.completions.create(model=MODEL, messages=messages, response_format={'type': 'json_object'}, temperature=0.1 if attempt == 0 else 0)
            raw = response.choices[0].message.content
            result = _parse(raw, citations, current_asset, request)
            problem = _quality_problem(result, action, history, current_asset, concept_name, focus, request)
        except Exception as exc:
            error = f'{type(exc).__name__}: {exc}'
            problem = 'The model call failed.'
        usage = getattr(response, 'usage', None)
        log_run(category='Tutoring', provider='openai', model=MODEL, step='v6_conversation_call', ref_id=f'{student_id}::{concept_id}', input_tokens=getattr(usage, 'prompt_tokens', 0), output_tokens=getattr(usage, 'completion_tokens', 0), latency_ms=round((time.time() - started) * 1000, 1), notes=f"level={learner_level};action={action};attempt={attempt + 1};quality_problem={problem or 'none'}", error=error, request={'student_id': student_id, 'concept_id': concept_id, 'question': question, 'request': request, 'history': history, 'current_asset': current_asset, 'focus': focus, 'graph_context': graph_context, 'citations': citations, 'attempt': attempt + 1}, response={'raw_model_output': raw, 'parsed': result} if response else None)
        if error:
            raise RuntimeError(error)
        if not problem:
            break
        messages.extend([{'role': 'assistant', 'content': raw}, {'role': 'user', 'content': problem + ' The displayed response includes answer plus presentation.sections. Replace all stale presentation content. Return the same JSON shape.'}])
    if problem:
        result = _fallback(request, citations)
    else:
        result = _flatten_repair(result)
    if _coverage_conflation(_visible_text(result)):
        result['answer'] = 'Branch coverage checks whether each decision outcome was exercised. It does not prove that every complete execution path was tested.'
        result['response_type'] = 'correctness_guard'
        result['asset'] = None
        result['presentation'] = {'kind': 'markdown', 'sections': []}
    active = result.get('asset') or current_asset
    result['focus'] = {'action': action, 'target': request['target'], 'language': request['language'], 'output_format': request['output_format'], 'modifiers': request['modifiers'], 'step_number': request.get('step_number'), 'asset_id': _asset_id(active), 'response_excerpt': result.get('answer', '')[:1000], 'presentation': result.get('presentation')}
    result['model'] = MODEL
    return result

"""Project only observable events. Never include reasoning or raw tool output."""
import json
import re


def command_rows(cmd):
    text = str(cmd.get('command') or '')[:500]
    code = cmd.get('exit_code')
    failed = cmd.get('ok') is False or code not in (0, None)
    yield ('Erreur commande' if failed else 'Commande', text + (f' · code {code}' if code is not None else ''))
    if not failed and code == 0:
        match = re.fullmatch(r"""(?i)\s*(?:cat|type|get-content)\s+(?:-literalpath\s+|-path\s+)?["']?([\w./\\:-]+)["']?\s*""", text)
        if match:
            yield ('Lecture', match.group(1))


def observed(raw):
    rows = []
    for line in raw.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get('type')
        item = event.get('item') or {}
        if kind in ('error','turn.failed'):
            rows.append(('Erreur', str(event.get('message') or event.get('error') or kind)[:500]))
        if kind not in ('item.started', 'item.completed') or not isinstance(item, dict):
            continue
        tool = item.get('type')
        if tool == 'command_execution':
            if kind == 'item.started':
                rows.append(('Commande en cours', str(item.get('command') or '')[:500]))
                continue
            failed = item.get('status')=='failed' or re.search(
                'access denied|permission denied|accès refus|unauthorizedaccess|blocked by policy',
                str(item.get('aggregated_output','')), re.I)
            rows.extend(command_rows(dict(item, ok=not failed)))
        elif tool == 'file_change':
            for change in item.get('changes') or []:
                if isinstance(change, dict):
                    action = {'add':'Création', 'delete':'Suppression', 'update':'Modification'}.get(
                        str(change.get('kind')), 'Changement')
                    rows.append((action + ' signalé(e)', f"{change.get('path')} · {item.get('status','')}"))
        elif tool in ('collab_tool_call', 'collab_agent_tool_call'):
            rows.append(('Activité agent Codex', str(item.get('tool') or tool)+' · '+str(item.get('status',''))))
    return rows


def test_diagnostics(output, limit=8):
    """Preserve failure lines independently of the regular tail of test output."""
    errors = re.compile(r'^(?:FAIL(?:ED)?\b|ERROR\b|Traceback\b)|'
                        r'\b(?:AssertionError|ImportError|ModuleNotFoundError|PermissionError|'
                        r'Access is denied|Permission denied|WinError\s+5)\b',re.I)
    seen = set()
    lines = []
    for line in output.splitlines():
        line = line.strip()
        if errors.search(line) and line not in seen:
            seen.add(line)
            if len(lines)<limit:
                lines.append(line[:320])
    return {'lines':lines,'more':max(0,len(seen)-limit)}


def timeline(d):
    if not isinstance(d, dict):
        return []
    rows = []
    def add(label, value):
        if value is not None and value != '':
            rows.append((label, str(value)[:600]))
    def metrics(data):
        keys = ('input_tokens','output_tokens','cached_input_tokens','eval_count','seconds','tokens_per_second')
        add('Métriques', ' · '.join(f'{k} = {data[k]}' for k in keys if data.get(k) is not None))
    r = d.get('codex') or d.get('result') or d
    if not isinstance(r, dict):
        r = d
    add('Création', d.get('created_utc'))
    if d.get('baseline'):
        add('Tests initiaux', d['baseline'].get('test_count'))
    if 'events' in r:
        rows.extend(r['events'])
    else:
        for cmd in r.get('commands') or []:
            rows.extend(command_rows(cmd))
        for err in r.get('errors') or []:
            add('Erreur', err)
    if r.get('method')=='direct_python_read':
        add('Lecture', r.get('reference_file'))
    for attempt in (r.get('local_result') or {}).get('attempts', []):
        for e in attempt.get('evidence', []):
            path = (e.get('result') or {}).get('path')
            add('Lecture' if path and e.get('ok') else 'Outil' if e.get('ok') else 'Erreur outil', path or e.get('tool'))
        for m in attempt.get('diagnostics', []):
            metrics(m)
        add('Résultat local', attempt.get('status'))
    for t in d.get('tasks', []):
        if not t.get('started_utc') and not t.get('analysis') and not t.get('error'):
            continue
        add('Sous-tâche', f"{t.get('id')} · {t.get('status')}")
        analysis = t.get('analysis') or {}
        for src in analysis.get('sources', []):
            add('Lecture', src.get('path'))
        for m in analysis.get('metrics', []):
            metrics(m)
        add('Erreur', t.get('error'))
    metrics(r.get('usage') or {})
    metrics(r)
    for name in d.get('changed_files', []):
        add('Candidat modifié', name)
    if d.get('tests_after'):
        outcome = d['tests_after']
        add('Tests indépendants', 'réussis' if outcome.get('passed') else 'échec')
        if not outcome.get('passed'):
            diagnostics = outcome.get('diagnostics') or {}
            for line in diagnostics.get('lines',[]):
                add('Erreur de test',line)
            if diagnostics.get('more'):
                add('Erreurs de test supplémentaires',diagnostics['more'])
    add('Erreur', d.get('error') or r.get('error'))
    add('Motif', d.get('reason') or r.get('reason'))
    add('Résultat', r.get('answer'))
    add('Statut', d.get('status'))
    add('Fin', d.get('finished_utc'))
    return rows

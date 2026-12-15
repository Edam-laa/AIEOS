"""AIEOS unified read-only mission gateway. No automatic cloud retries or writes to project files.
Uses existing aieos_graph, local agent and Codex V0.7. Reports are private local JSON.
"""
import argparse
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent
REPORTS = ROOT / 'mission_receipts'


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, data):
    # Atomic replacement; never replay a receipt marked running after interruption.
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=True, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def list_receipts(directory, limit=10):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Limit must be an integer from 1 to 100')
    rows = []
    fields = ('mission_id', 'project', 'engine', 'status', 'created_utc')
    for path in Path(directory).glob('*.json'):
        try:
            receipt = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(receipt, dict):
            continue
        receipt.setdefault('engine', receipt.get('engine_requested'))
        if all(isinstance(receipt.get(key), str) for key in fields):
            rows.append({key: receipt[key] for key in fields})
    rows.sort(key=lambda row: row['created_utc'], reverse=True)
    return rows[:limit]


def validate(project, root, files, prompt, engine, first_line, approve, estimate, allow_git):
    from aieos_graph import number
    from aieos_local_agent import ToolRegistry
    if not project.strip() or not prompt.strip() or len(prompt) > 12000:
        raise ValueError('Project and prompt required; prompt max 12000 characters')
    if engine not in ('auto', 'local', 'codex', 'python'):
        raise ValueError('Unknown engine')
    if first_line and (engine not in ('auto', 'python') or len(files) != 1 or allow_git):
        raise ValueError('--first-line requires auto/python, exactly one --file, no --git')
    if engine == 'python' and not first_line:
        raise ValueError('Python supports only explicit --first-line in this release')
    if approve and engine != 'codex':
        raise ValueError('--approve-codex requires explicit --engine codex')
    if engine == 'codex' and (len(files) != 1 or allow_git):
        raise ValueError('Codex V0.7 requires one root-level reference file and no --git')
    if engine == 'codex' and approve and (not number(estimate) or estimate <= 0):
        raise ValueError('Provide a positive manual --estimate (percent per window)')
    # Reuse approved local paths and reject obvious secrets even on explicit Codex route.
    return ToolRegistry(root, files, allow_git)


def python_first_line(registry, filename):
    key = Path(filename).as_posix()
    p = registry.files[key]
    if p.resolve(strict=True) != p or not p.is_file():
        raise ValueError('Reference changed location')
    with p.open('r', encoding='utf-8-sig') as f:
        line = f.readline(8193)
    if len(line) > 8192:
        raise ValueError('First line exceeds 8192 characters')
    if not line:
        raise ValueError('Empty file')
    return {'status': 'verified', 'answer': line.rstrip('\r\n'), 'reference_file': filename,
            'cloud_execution_attempted': False, 'method': 'direct_python_read'}


def local_graph(project, root, files, prompt, allow_git, category, routing_model, mission_id, db, *, model=None, effort=None):
    from aieos_graph import build_graph
    from langgraph.checkpoint.sqlite import SqliteSaver
    with SqliteSaver.from_conn_string(str(db)) as saver:
        from functools import partial
        from aieos_graph import run_local
        g = build_graph(saver, classifier=lambda _: (category, routing_model),
                        local_runner=partial(run_local, model=model, effort=effort))
        cfg = {'configurable': {'thread_id': mission_id}}
        g.invoke({'project': project, 'prompt': prompt, 'local_requested': True,
                  'project_root': str(root), 'allowed_files': files, 'allow_git': allow_git,
                  'require_tool': 'read_file' if files else None}, cfg)
        state = g.get_state(cfg)
        return {'status': state.values['decision']['status'], 'decision': state.values['decision'],
                'local_result': state.values.get('local_result'), 'pending_nodes': list(state.next),
                'cloud_execution_attempted': False, 'graph_mission_id': mission_id}


def run(project, root, files, prompt, engine='auto', first_line=False, approve=False,
        estimate=None, allow_git=False, reports=REPORTS, db=ROOT/'aieos_graph.sqlite3',
        classifier=None, local_runner=local_graph, codex_runner=None, selected_model=None, effort=None):
    registry = validate(project, root, files, prompt, engine, first_line, approve, estimate, allow_git)
    if (selected_model or effort) and (engine not in ('local','codex') or not selected_model):
        raise ValueError('Explicit engine and model required')
    settings = dict(model=selected_model, effort=effort) if selected_model else {}
    reports = Path(reports)
    reports.mkdir(exist_ok=True, parents=True)
    ident = uuid.uuid4().hex
    path = reports / (ident+'.json')
    report = {'mission_id': ident, 'project': project, 'root': str(registry.root), 'files': files,
              'prompt': prompt, 'engine_requested': engine, 'created_utc': now(),
              'status': 'running', 'cloud_execution_attempted': False}
    report.update(settings)
    save(path, report)
    try:
        if first_line:
            report['engine'] = 'python'
            result = python_first_line(registry, files[0])
        elif engine == 'codex':
            report['engine'] = 'codex'
            if not approve:
                result = {'status': 'approval_required', 'cloud_execution_attempted': False,
                          'reason': 'Explicit --approve-codex and --estimate required for one read-only cloud mission'}
            else:
                if codex_runner is None:
                    from aieos_codex import run_mission
                    codex_runner = run_mission
                # Record uncertainty before the call; never infer that an interrupted call was free.
                report['cloud_execution_attempted'] = None
                save(path, report)
                result = codex_runner(project, registry.root, files[0], prompt, estimate, True, **settings)
        else:
            if len(prompt) > 2000:
                result = {'status': 'needs_review', 'cloud_execution_attempted': False,
                          'reason': 'Local agent supports 2000 characters; split into bounded tasks, no silent truncation'}
            else:
                if engine == 'local' and selected_model:
                    classifier = lambda _: ('local', selected_model)
                if classifier is None:
                    from aieos_graph import classify
                    classifier = classify
                category, model = classifier(prompt)
                report.update(route=category, routing_model=model)
                if category != 'local':
                    result = {'status': 'needs_review', 'cloud_execution_attempted': False,
                              'reason': 'Nonlocal route: no automatic cloud call. Review and explicitly choose read-only Codex if appropriate.'}
                else:
                    report['engine'] = 'local'
                    result = local_runner(project, registry.root, files, prompt, allow_git, category, model, ident, db, **settings)
        report['result'] = result
        report['status'] = result['status']
        report['cloud_execution_attempted'] = result.get('cloud_execution_attempted')
    except Exception as exc:
        report.update(status='needs_review', error_type=type(exc).__name__, error=str(exc)[:500])
    report['finished_utc'] = now()
    save(path, report)
    return report, path


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root/'README.md').write_text('# AIEOS — test\nnext\n', encoding='utf-8')
        self.classifier = Mock(return_value=('local','fake'))
        self.local = Mock(return_value={'status':'local_answered','cloud_execution_attempted':False})
        self.codex = Mock(return_value={'status':'completed_unverified','cloud_execution_attempted':True})
    def go(self, **kwargs):
        return run('TEST', self.root, ['README.md'], kwargs.pop('prompt','Read README'),
                   reports=self.root/'receipts', classifier=self.classifier,
                   local_runner=self.local, codex_runner=self.codex, **kwargs)
    def test_python_exact(self):
        r,p=self.go(first_line=True)
        self.assertEqual(r['result']['answer'],'# AIEOS — test')
        self.assertEqual(r['status'],'verified'); self.classifier.assert_not_called(); self.codex.assert_not_called()
        self.assertEqual(json.loads(p.read_text()),r)
    def test_auto_local(self):
        r,_=self.go(); self.assertEqual(r['status'],'local_answered'); self.local.assert_called_once(); self.codex.assert_not_called()
    def test_auto_engineering_never_cloud(self):
        self.classifier.return_value=('engineering','fake')
        r,_=self.go(); self.assertEqual(r['status'],'needs_review'); self.local.assert_not_called(); self.codex.assert_not_called()
    def test_codex_requires_approval(self):
        r,_=self.go(engine='codex'); self.assertEqual(r['status'],'approval_required'); self.codex.assert_not_called()
    def test_explicit_codex(self):
        r,_=self.go(engine='codex',approve=True,estimate=5)
        self.assertEqual(r['status'],'completed_unverified'); self.assertTrue(r['cloud_execution_attempted']); self.codex.assert_called_once(); self.classifier.assert_not_called()
    def test_codex_interruption_uncertain(self):
        self.codex.side_effect=RuntimeError('simulated failure')
        r,p=self.go(engine='codex',approve=True,estimate=5)
        self.assertIsNone(r['cloud_execution_attempted']); self.assertEqual(json.loads(p.read_text())['status'],'needs_review'); self.codex.assert_called_once()
    def test_long_local_not_truncated(self):
        r,_=self.go(prompt='x'*2001); self.assertEqual(r['status'],'needs_review'); self.local.assert_not_called(); self.classifier.assert_not_called()
    def test_auto_cannot_approve_cloud(self):
        with self.assertRaises(ValueError): self.go(approve=True,estimate=5)
        self.codex.assert_not_called()
    def test_estimate_required(self):
        with self.assertRaises(ValueError): self.go(engine='codex',approve=True)
        self.codex.assert_not_called()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest='cmd',required=True)
    sub.add_parser('self-test')
    history=sub.add_parser('list'); history.add_argument('--limit',type=int,default=10)
    s=sub.add_parser('show'); s.add_argument('id')
    a=sub.add_parser('run'); a.add_argument('--project',required=True); a.add_argument('--root',type=Path,default=ROOT)
    a.add_argument('--file',action='append',default=[]); a.add_argument('--prompt',required=True)
    a.add_argument('--engine',choices=('auto','python','local','codex'),default='auto')
    a.add_argument('--first-line',action='store_true'); a.add_argument('--git',action='store_true')
    a.add_argument('--approve-codex',action='store_true'); a.add_argument('--estimate',type=float)
    a.add_argument('--model')
    a.add_argument('--effort')
    args=p.parse_args()
    if args.cmd=='self-test':
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    if args.cmd=='show':
        try:
            if uuid.UUID(hex=args.id).hex != args.id: raise ValueError('Invalid mission ID')
            print((REPORTS/(args.id+'.json')).read_text(encoding='utf-8'))
        except (ValueError,OSError) as exc: p.error(str(exc))
        return 0
    try:
        if args.cmd=='list':
            print(json.dumps(list_receipts(REPORTS, args.limit), indent=2))
            return 0
        report,path=run(args.project,args.root,args.file,args.prompt,args.engine,args.first_line,args.approve_codex,args.estimate,args.git,selected_model=args.model,effort=args.effort)
    except (ValueError,OSError,ImportError) as exc: p.error(str(exc))
    print(json.dumps(report,ensure_ascii=True,indent=2)); print('receipt:',path)
    return 0 if report['status'] in ('verified','local_answered','completed_unverified') else 1

if __name__=='__main__': raise SystemExit(main())

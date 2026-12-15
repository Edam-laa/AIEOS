"""AIEOS: persistent admission and read-only local agent execution.
No Codex inference or arbitrary shell execution.
"""
import argparse
import json
import math
import os
import tempfile
import unittest
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import TypedDict

# This prototype uses local checkpoints only, no external tracing service.
os.environ['LANGSMITH_TRACING'] = 'false'
os.environ['LANGCHAIN_TRACING_V2'] = 'false'
os.environ['LANGSMITH_TRACING_V2'] = 'false'
ROOT = Path(__file__).resolve().parent
RESERVE = 10.0  # proposed conservative policy; not a measured cost

def utcnow():
    return datetime.now(timezone.utc)


def timestamp(value):
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and 0 <= value <= 100)


def admission(snapshot, estimate=None, now=None, *, reserve=RESERVE):
    """Fail closed. Estimate is a manual hypothesis, never proof of capacity."""
    now = now or utcnow()
    def decision(status, reason, **extra):
        return dict(status=status, reason=reason, reserve_percent=reserve, **extra)
    if not number(reserve):
        return decision('quota_unknown', 'Invalid reserve')
    if not isinstance(snapshot, dict) or snapshot.get('status') != 'read_only':
        return decision('quota_unknown', 'Quota unavailable; recheck required')
    checked = timestamp(snapshot.get('checked_at_utc'))
    if checked is None or not -5 <= (now - checked).total_seconds() <= 120:
        return decision('quota_unknown', 'Stale or invalid quota timestamp')
    windows = snapshot.get('windows')
    if not isinstance(windows, list):
        return decision('quota_unknown', 'Missing windows')
    relevant = [w for w in windows if isinstance(w, dict) and w.get('bucket') == 'codex']
    if len(relevant) != 2 or {w.get('window') for w in relevant} != {'primary', 'secondary'}:
        return decision('quota_unknown', 'Expected exactly two Codex windows')
    for w in relevant:
        used, remaining = w.get('used_percent'), w.get('remaining_percent')
        if not number(used) or not number(remaining) or abs(used + remaining - 100) > .01:
            return decision('quota_unknown', 'Invalid quota percentages')
        reset = timestamp(w.get('resets_at_utc'))
        if reset is None or reset <= now:
            return decision('quota_unknown', 'Invalid or elapsed reset; fresh quota needed')
        if w.get('window_minutes') != {'primary': 300, 'secondary': 10080}[w['window']]:
            return decision('quota_unknown', 'Unexpected window duration; review policy')
    remaining = {w['window']: w['remaining_percent'] for w in relevant}
    exhausted = [w for w in relevant if w['remaining_percent'] == 0]
    if exhausted:
        retry = max(timestamp(w['resets_at_utc']) for w in exhausted)
        return decision('quota_blocked', 'At least one Codex window exhausted',
                        remaining=remaining, retry_not_before_utc=retry.isoformat())
    if any(w.get('limit_reached_type') is not None for w in relevant):
        return decision('quota_unknown', 'Provider reports a limit; do not assume availability', remaining=remaining)
    if estimate is None:
        return decision('needs_estimate', 'No calibrated cost estimate; manual planning required', remaining=remaining)
    if not number(estimate) or estimate <= 0:
        return decision('needs_estimate', 'Invalid manual estimate', remaining=remaining)
    short = [w for w in relevant if w['remaining_percent'] < estimate + reserve]
    if short:
        retry = max(timestamp(w['resets_at_utc']) for w in short)
        return decision('insufficient_budget', 'Manual estimate plus reserve exceeds a window',
                        remaining=remaining, estimated_percent_each_window=estimate,
                        retry_not_before_utc=retry.isoformat())
    return decision('candidate_only', 'Manual estimate fits both windows; no execution authorized', remaining=remaining, estimated_percent_each_window=estimate)


class Mission(TypedDict, total=False):
    project: str
    prompt: str
    estimate: float | None
    route: str
    routing_model: str
    snapshot: dict
    decision: dict
    local_requested: bool
    project_root: str
    allowed_files: list[str]
    allow_git: bool
    require_tool: str | None
    local_result: dict


def classify(prompt):
    from aieos import DEFAULT_MODEL, MODELS, OllamaProvider, route
    for model in (DEFAULT_MODEL, *(m for m in MODELS if m != DEFAULT_MODEL)):
        try:
            category, _ = route(OllamaProvider(model), prompt)
            return category, model
        except (ValueError, OSError, RuntimeError, TimeoutError):
            continue
    return 'action', 'classification_failed'


def quota_reader():
    from codex_quota import read_quota
    return read_quota()


def run_local(state, *, model=None, effort=None):
    from aieos import DEFAULT_MODEL
    from aieos_local_agent import ToolRegistry, run_auto
    registry = ToolRegistry(state['project_root'], state.get('allowed_files', []), state.get('allow_git', False))
    from aieos_local_agent import LocalProvider
    return run_auto(state['prompt'], registry, model=model or DEFAULT_MODEL,
                    factory=lambda name: LocalProvider(name, effort), require_tool=state.get('require_tool'))


def local_update(state, runner=run_local):
    try:
        result = runner(state)
        if not isinstance(result, dict) or result.get('cloud_execution') is not False:
            raise ValueError('Invalid local result')
    except Exception as exc:
        return {'decision': {'status': 'local_needs_review', 'reason': 'Local execution failed: ' + type(exc).__name__}}
    return {'local_result': result, 'decision': {
        'status': 'local_answered' if result.get('status') == 'answered' else 'local_needs_review',
        'reason': 'Read-only local agent; inspect answer and evidence. No independent verification.'}}


def build_graph(saver, classifier=classify, quota=quota_reader, local_runner=run_local):
    from langgraph.graph import StateGraph, START, END
    from langgraph.types import interrupt
    def classify_node(state):
        category, model = classifier(state['prompt'])
        if category not in ('engineering', 'local', 'research', 'action'):
            category = 'action'
        return {'route': category, 'routing_model': model}
    def other_node(state):
        if state['route'] == 'local' and state.get('local_requested'):
            return local_update(state, local_runner)
        return {'decision': {'status': 'local_candidate' if state['route'] == 'local' else 'needs_review',
                             'reason': 'Planning only; no task executed'}}
    def probe_node(state):
        if state.get('local_requested'):
            return {'decision': {'status': 'needs_review', 'reason': 'Local-only run: engineering route requires separate planning'}}
        try:
            snap = quota()
        except Exception as exc:
            snap = {'status': 'unavailable', 'error_type': type(exc).__name__}
        return {'snapshot': snap, 'decision': admission(snap, state.get('estimate'))}
    def pause_node(state):
        interrupt(state['decision'])
        # On resume, always go through a fresh quota read. No external action here.
        return {}
    g = StateGraph(Mission)
    for name, fn in [('classify', classify_node), ('other', other_node), ('quota', probe_node), ('pause', pause_node)]:
        g.add_node(name, fn)
    g.add_edge(START, 'classify')
    g.add_conditional_edges('classify', lambda s: 'quota' if s['route'] == 'engineering' else 'other', {'quota':'quota', 'other':'other'})
    g.add_edge('other', END)
    g.add_conditional_edges('quota', lambda s: 'pause' if s['decision']['status'] in ('quota_unknown','quota_blocked','insufficient_budget') else 'end', {'pause':'pause','end':END})
    g.add_edge('pause', 'quota')
    return g.compile(checkpointer=saver)


def example(primary=0, secondary=79, now=None):
    now = now or utcnow()
    return {'status': 'read_only', 'checked_at_utc': now.isoformat(), 'windows': [
        {'bucket':'codex','window':name,'used_percent':100-rem,'remaining_percent':rem,'window_minutes':minutes,
         'resets_at_utc':(now+timedelta(minutes=minutes)).isoformat(),'limit_reached_type':None}
        for name,rem,minutes in [('primary',primary,300),('secondary',secondary,10080)]]}


class PolicyTests(unittest.TestCase):
    def test_local_result(self):
        r={'status':'answered','cloud_execution':False}
        self.assertEqual(local_update({},lambda s:r)['decision']['status'],'local_answered')
    def test_local_incomplete(self):
        self.assertEqual(local_update({},lambda s:{'status':'incomplete','cloud_execution':False})['decision']['status'],'local_needs_review')
    def test_local_error(self):
        def fail(s): raise ValueError('invalid')
        self.assertEqual(local_update({},fail)['decision']['status'],'local_needs_review')
    def test_local_cloud_flag(self):
        self.assertEqual(local_update({},lambda s:{'status':'answered','cloud_execution':True})['decision']['status'],'local_needs_review')
    def test_exhausted_primary(self): self.assertEqual(admission(example(), 5)['status'], 'quota_blocked')
    def test_exhausted_secondary(self): self.assertEqual(admission(example(90,0), 5)['status'], 'quota_blocked')
    def test_both_exhausted(self):
        s=example(0,0); self.assertEqual(admission(s,5)['retry_not_before_utc'],s['windows'][1]['resets_at_utc'])
    def test_unknown(self): self.assertEqual(admission({}, 5)['status'], 'quota_unknown')
    def test_stale(self): self.assertEqual(admission(example(80,80,utcnow()-timedelta(minutes=3)),5)['status'],'quota_unknown')
    def test_estimate_required(self): self.assertEqual(admission(example(80,79))['status'],'needs_estimate')
    def test_reserve(self): self.assertEqual(admission(example(14,79),5)['status'],'insufficient_budget')
    def test_candidate(self): self.assertEqual(admission(example(80,79),5)['status'],'candidate_only')
    def test_missing_window(self):
        s=example(); s['windows'].pop(); self.assertEqual(admission(s,5)['status'],'quota_unknown')
    def test_limit_flag(self):
        s=example(80,79); s['windows'][0]['limit_reached_type']='rate_limit_reached'; self.assertEqual(admission(s,5)['status'],'quota_unknown')
    def test_elapsed_reset(self):
        s=example(); s['windows'][0]['resets_at_utc']=(utcnow()-timedelta(seconds=1)).isoformat(); self.assertEqual(admission(s,5)['status'],'quota_unknown')
    def test_inconsistent(self):
        s=example(); s['windows'][0]['used_percent']=5; self.assertEqual(admission(s,5)['status'],'quota_unknown')


class GraphTests(unittest.TestCase):
    def setUp(self):
        try:
            from langgraph.checkpoint.sqlite import SqliteSaver
            from langgraph.types import Command
        except ImportError:
            self.skipTest('Install LangGraph and SQLite checkpointer to validate graph')
        self.saver=SqliteSaver; self.command=Command
    def test_restart_and_recheck(self):
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'test.sqlite3'); cfg={'configurable':{'thread_id':'test'}}
            with self.saver.from_conn_string(path) as saver:
                graph=build_graph(saver,lambda p:('engineering','fake'),lambda:example())
                graph.invoke({'project':'TEST','prompt':'test','estimate':5},cfg)
                self.assertEqual(graph.get_state(cfg).values['decision']['status'],'quota_blocked')
                self.assertTrue(graph.get_state(cfg).next)
            with self.saver.from_conn_string(path) as saver:
                graph=build_graph(saver,lambda p: self.fail('classification repeated'),lambda:example(80,79))
                graph.invoke(self.command(resume=True),cfg)
                self.assertEqual(graph.get_state(cfg).values['decision']['status'],'candidate_only')
                self.assertFalse(graph.get_state(cfg).next)
    def test_resume_still_blocked(self):
        with self.saver.from_conn_string(':memory:') as saver:
            graph=build_graph(saver,lambda p:('engineering','fake'),lambda:example())
            cfg={'configurable':{'thread_id':'test'}}
            graph.invoke({'project':'TEST','prompt':'test','estimate':5},cfg)
            graph.invoke(self.command(resume=True),cfg)
            self.assertTrue(graph.get_state(cfg).next)
            self.assertEqual(graph.get_state(cfg).values['decision']['status'],'quota_blocked')
    def test_local_run_persists(self):
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'local.sqlite3'); cfg={'configurable':{'thread_id':'local-run'}}
            result={'status':'answered','cloud_execution':False,'attempts':[{'answer':'ABC','evidence':[]}]}
            with self.saver.from_conn_string(path) as saver:
                graph=build_graph(saver,lambda p:('local','fake'),lambda:self.fail('quota called'),lambda state:result)
                graph.invoke({'project':'TEST','prompt':'test','local_requested':True},cfg)
                self.assertEqual(graph.get_state(cfg).values['decision']['status'],'local_answered')
            with self.saver.from_conn_string(path) as saver:
                graph=build_graph(saver)
                self.assertEqual(graph.get_state(cfg).values['local_result'],result)
                self.assertFalse(graph.get_state(cfg).next)
    def test_run_engineering_no_cloud(self):
        with self.saver.from_conn_string(':memory:') as saver:
            graph=build_graph(saver,lambda p:('engineering','fake'),lambda:self.fail('quota called'),lambda s:self.fail('local called'))
            cfg={'configurable':{'thread_id':'eng'}}
            graph.invoke({'project':'TEST','prompt':'test','local_requested':True},cfg)
            self.assertEqual(graph.get_state(cfg).values['decision']['status'],'needs_review')
    def test_local_no_quota_read(self):
        with self.saver.from_conn_string(':memory:') as saver:
            graph=build_graph(saver,lambda p:('local','fake'),lambda:self.fail('quota called'))
            cfg={'configurable':{'thread_id':'test'}}
            graph.invoke({'project':'TEST','prompt':'test'},cfg)
            self.assertEqual(graph.get_state(cfg).values['decision']['status'],'local_candidate')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',type=Path,default=ROOT/'aieos_graph.sqlite3')
    subs=p.add_subparsers(dest='cmd',required=True)
    subs.add_parser('self-test')
    plan=subs.add_parser('plan'); plan.add_argument('--project',required=True); plan.add_argument('--prompt',required=True); plan.add_argument('--estimate',type=float)
    run=subs.add_parser('run',help='Run local-only read-only mission; no Codex inference')
    run.add_argument('--project',required=True)
    run.add_argument('--root',type=Path,default=ROOT)
    run.add_argument('--file',action='append',default=[])
    run.add_argument('--git',action='store_true')
    run.add_argument('--require-tool',choices=('list_files','read_file','git_status'))
    run.add_argument('--prompt',required=True)
    for cmd in ('show','resume'):
        subs.add_parser(cmd).add_argument('id')
    a=p.parse_args()
    if a.cmd=='self-test':
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromModule(__import__(__name__)))
        return 0 if result.wasSuccessful() and not result.skipped else 1
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.types import Command
    except ImportError:
        p.error('Missing LangGraph dependencies; install langgraph and langgraph-checkpoint-sqlite in a venv')
    if a.cmd=='plan':
        if not a.project.strip() or not a.prompt.strip() or len(a.prompt)>6000: p.error('Invalid project/prompt (max 6000 characters)')
        if a.estimate is not None and (not number(a.estimate) or a.estimate<=0): p.error('estimate must be > 0 and <= 100')
    if a.cmd=='run':
        from aieos_local_agent import ToolRegistry
        if not a.project.strip() or not a.prompt.strip() or len(a.prompt)>2000: p.error('Invalid project/prompt (max 2000 characters)')
        try:
            ToolRegistry(a.root,a.file,a.git)
        except (ValueError,OSError) as exc:
            p.error(str(exc))
        if a.require_tool=='read_file' and not a.file: p.error('Approve a file with --file')
        if a.require_tool=='git_status' and not a.git: p.error('Approve Git status with --git')
    ident=uuid.uuid4().hex if a.cmd in ('plan','run') else a.id
    cfg={'configurable':{'thread_id':ident}}
    print('mission_id:',ident,flush=True)
    with SqliteSaver.from_conn_string(str(a.db)) as saver:
        graph=build_graph(saver)
        if a.cmd=='plan':
            graph.invoke({'project':a.project,'prompt':a.prompt,'estimate':a.estimate},cfg)
        elif a.cmd=='run':
            graph.invoke({'project':a.project,'prompt':a.prompt,'local_requested':True,'project_root':str(a.root.resolve()),'allowed_files':a.file,'allow_git':a.git,'require_tool':a.require_tool},cfg)
        else:
            state=graph.get_state(cfg)
            if not state.values: p.error('Unknown mission ID')
            if a.cmd=='resume':
                if not state.next: p.error('Mission is not paused')
                if state.next != ('pause',): p.error('Unexpected interrupted state; inspect before retrying')
                graph.invoke(Command(resume=True),cfg)
        state=graph.get_state(cfg)
        print(json.dumps({'mission_id':ident,'project':state.values.get('project'),'route':state.values.get('route'),'routing_model':state.values.get('routing_model'),'decision':state.values.get('decision'),'local_result':state.values.get('local_result'),'pending_nodes':list(state.next),'cloud_execution':False},indent=2,ensure_ascii=True))
    return 0

if __name__=='__main__': raise SystemExit(main())

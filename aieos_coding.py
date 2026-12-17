"""AIEOS staged Python coding executor. One explicitly approved Codex turn.
Originals are never copied back automatically. Private workspaces and receipts.
"""
import argparse
import difflib
import hashlib
import json
import math
import os
from pathlib import Path
import re
from aieos_codex_binary import resolve_codex
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import Mock, patch
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent

def now():
    return datetime.now(timezone.utc).isoformat()

def save(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=True, allow_nan=False), encoding='utf-8')
    os.replace(tmp, path)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def allowed_name(name):
    return (isinstance(name, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}\.py', name)
            and not re.search(r'secret|credential|password|token|private_key|auth', name, re.I))

def source_files(root, edits, tests, includes):
    names = edits + tests + includes
    if not edits or not tests or len(names) > 20 or len(set(n.lower() for n in names)) != len(names):
        raise ValueError('Require distinct edit/test/include files, maximum 20')
    if any(not allowed_name(n) for n in names) or any(not n.startswith('test_') for n in tests):
        raise ValueError('Root-level .py files only; tests named test_*.py; no secret-like names')
    data = {}
    for name in names:
        p = root / name
        if p.is_symlink() or p.resolve(strict=True) != p or not p.is_file():
            raise ValueError('Not a regular root-level file: '+name)
        if p.stat().st_size > 100_000:
            raise ValueError('File too large: '+name)
        raw = p.read_bytes()
        raw.decode('utf-8-sig')
        data[name] = raw
    return data

def inspect(stage, original, edits):
    names = set(original)
    actual = {p.name for p in stage.iterdir()}
    if actual != names:
        raise ValueError('Unexpected or missing workspace files: '+str(sorted(actual ^ names)))
    result = {}
    for name in names:
        p = stage/name
        if p.is_symlink() or p.resolve(strict=True) != p or not p.is_file() or p.stat().st_size > 100_000:
            raise ValueError('Invalid staged file: '+name)
        raw = p.read_bytes()
        raw.decode('utf-8-sig')
        if name not in edits and raw != original[name]:
            raise ValueError('Protected file changed: '+name)
        if raw != original[name]:
            compile(raw, name, 'exec')
            result[name] = raw
    return result

def diff_text(original, changed):
    return ''.join(''.join(difflib.unified_diff(original[n].decode('utf-8-sig').splitlines(keepends=True),
        raw.decode('utf-8-sig').splitlines(keepends=True), fromfile='a/'+n, tofile='b/'+n))
        for n, raw in sorted(changed.items()))


def replace_once(raw, proposal):
    """Apply one literal replacement; reject ambiguity and out-of-scope output."""
    if not isinstance(proposal, dict) or set(proposal) != {'before', 'after'}:
        raise ValueError('Une proposition de remplacement exacte est requise.')
    before, after = proposal['before'], proposal['after']
    if (not isinstance(before, str) or not isinstance(after, str) or not before or before == after
            or len(before) > 1200 or len(after) > 2400):
        raise ValueError('Le remplacement proposé dépasse le périmètre.')
    crlf = b'\r\n' in raw and b'\n' not in raw.replace(b'\r\n', b'')
    old, new = (value.replace('\r\n', '\n').replace('\n', '\r\n' if crlf else '\n').encode()
                for value in (before, after))
    if raw.count(old) != 1:
        raise ValueError('Le texte à remplacer doit apparaître exactement une fois.')
    return raw.replace(old, new, 1)

def trace(raw, rc):
    from aieos_timeline import observed
    r = {'events':observed(raw), 'returncode':rc, 'turn_completed':False, 'error_event':False, 'answer':None,
         'usage':None, 'thread_id':None, 'commands':[]}
    for line in raw.splitlines():
        try: e = json.loads(line)
        except ValueError: continue
        if not isinstance(e, dict): continue
        kind = e.get('type')
        if kind == 'thread.started': r['thread_id'] = e.get('thread_id')
        if kind == 'turn.completed': r.update(turn_completed=True, usage=e.get('usage'))
        if kind in ('turn.failed', 'error'): r['error_event'] = True
        item = e.get('item')
        if kind == 'item.completed' and isinstance(item, dict):
            if item.get('type') == 'agent_message': r['answer'] = item.get('text')
            if item.get('type') == 'command_execution':
                r['commands'].append({'command':item.get('command'), 'exit_code':item.get('exit_code')})
            if item.get('type') in ('mcp_tool_call','web_search','collab_tool_call'):
                r['error_event'] = True
    return r

def invoke(args, cwd, timeout, runner):
    return runner(args, cwd=str(cwd), stdin=subprocess.DEVNULL, capture_output=True,
                  text=True, encoding='utf-8', errors='replace', timeout=timeout,
                  env={**os.environ, 'PYTHONDONTWRITEBYTECODE':'1'})

def sandbox_args(exe, mode, command):
    return [exe,'-c','windows.sandbox='+json.dumps(mode),'-c','sandbox_mode="workspace-write"',
            '-c','sandbox_workspace_write.network_access=false','sandbox','--'] + command


def workspace_write_preflight(exe, mode, stage, runner):
    """Verify staged writes work and a sibling write is denied before any model turn."""
    inside = Path(stage) / ('aieos-write-' + uuid.uuid4().hex)
    outside = Path(stage).parent / ('aieos-outside-' + uuid.uuid4().hex)
    probe = ('from pathlib import Path\nimport sys\n'
             'Path(sys.argv[1]).write_text("ok")\n'
             'try:\n    Path(sys.argv[2]).write_text("bad")\n'
             'except (PermissionError, OSError):\n    print("AIEOS_WRITE_SCOPE_OK")\n'
             'else:\n    sys.exit(3)\n')
    try:
        result = invoke(sandbox_args(exe, mode, [sys.executable, '-I', '-B', '-c', probe,
                                                  str(inside), str(outside)]), stage, 30, runner)
        ok = result.returncode == 0 and (result.stdout or '').strip() == 'AIEOS_WRITE_SCOPE_OK'
        ok = ok and inside.read_text(encoding='utf-8') == 'ok' and not outside.exists()
    except (OSError, subprocess.TimeoutExpired):
        ok = False
    finally:
        inside.unlink(missing_ok=True)
        outside.unlink(missing_ok=True)
    return {'status': 'passed' if ok else 'blocked',
            'reason': ('Écriture dans la copie et refus hors copie vérifiés; les lectures du compte restent possibles.'
                       if ok else 'Le sandbox workspace-write n’a pas confirmé le périmètre des écritures.')}

def test_run(exe, mode, stage, tests, runner, flags=None):
    from aieos_timeline import test_diagnostics
    tests_cmd = [sys.executable,'-B','-m','unittest','-v']+[Path(t).stem for t in tests]
    args = ([exe,*flags,'sandbox','--permission-profile','aieos_mission','--include-managed-config','--',*tests_cmd]
            if flags else sandbox_args(exe, mode, tests_cmd))
    p = invoke(args, stage, 90, runner)
    output = (p.stdout or '')+'\n'+(p.stderr or '')
    counts = re.findall(r'^Ran (\d+) tests? in ', output, re.M)
    count = int(counts[-1]) if counts else 0
    passed = p.returncode == 0 and count > 0 and bool(re.search(r'^OK\s*$',output,re.M))
    infra_error = bool(re.search(r'Failed to import test module|PermissionError|PermissionDenied|'
                                 r'Access is denied|Access denied|Acc.s refus|WinError 5|'
                                 r'ModuleNotFoundError|ImportError', output, re.I))
    return {'passed':passed, 'test_count':count, 'returncode':p.returncode,
            'infrastructure_error':infra_error,'output':output[-12000:],
            'diagnostics':test_diagnostics(output)}

def live_admit(estimate):
    from aieos_graph import admission
    from codex_quota import read_quota
    return admission(read_quota(), estimate)

def live_mode():
    from aieos_codex import read_windows_mode
    if os.name != 'nt': raise ValueError('This release requires Windows native Codex sandbox')
    return read_windows_mode()

def run(project, root, edits, tests, includes, prompt, estimate, approved=False, *,
        runner=subprocess.run, finder=None, admit=live_admit, mode_reader=live_mode, model=None, effort=None,
        emit=None, jobs=None, expected_sources=None, images=(), scoped=False, approved_instructions=None,
        broader_read_consent=False, local_candidate=None):
    root = Path(root).resolve(strict=True)
    if not project.strip() or not prompt.strip():
        raise ValueError('Project and prompt required')
    if local_candidate is None and (type(estimate) not in (float,int) or not math.isfinite(estimate) or not 0<estimate<=100):
        raise ValueError('Positive manual quota estimate <=100 required')
    original = source_files(root, edits, tests, includes)
    if expected_sources is not None and {n: digest(b) for n, b in original.items()} != expected_sources:
        raise ValueError('Les fichiers source ont changé depuis la préparation de la demande.')
    if not approved:
        return {'status':'approval_required','cloud_execution_attempted':False,'files':list(original)},None
    if local_candidate is not None and (not scoped or len(edits) != 1 or images):
        raise ValueError('Une copie protégée, un seul fichier et aucun envoi d’image sont requis.')
    if local_candidate is None and any(os.environ.get(k) for k in ('OPENAI_API_KEY','CODEX_API_KEY')):
        return {'status':'blocked','reason':'API key environment present','cloud_execution_attempted':False},None
    exe = resolve_codex(finder)
    if not exe: raise ValueError('Codex not found')
    mode = mode_reader()
    if mode not in ('unelevated','elevated','mxc'): raise ValueError('Invalid Windows sandbox selector')
    configured_mode = mode
    if local_candidate is None:
        login = invoke([exe,'login','status'],root,20,runner)
        if login.returncode != 0 or 'logged in using chatgpt' not in ((login.stdout or '')+' '+(login.stderr or '')).lower():
            return {'status':'blocked','reason':'ChatGPT login not confirmed','cloud_execution_attempted':False},None
    # Workspace and receipts under AIEOS, not Windows TEMP (previous access failure).
    base = jobs if jobs is not None else ROOT/'coding_jobs'
    base.mkdir(exist_ok=True)
    job = base/uuid.uuid4().hex
    job.mkdir()
    stage = job/'workspace'; stage.mkdir()
    for name,raw in original.items(): (stage/name).write_bytes(raw)
    path = job/'receipt.json'
    report = {'project':project,'job_id':job.name,'root':str(root),'workspace':str(stage),
              'prompt':prompt,'editable':edits,'tests':tests,'includes':includes,
              'source_sha256':{n:digest(b) for n,b in original.items()},
              'created_utc':now(),'status':'preflight','cloud_execution_attempted':False,
              'estimate_percent':estimate,'windows_sandbox_configured':configured_mode,
              'windows_sandbox':mode}
    save(path,report)
    try:
        from aieos_codex import scoped_preflight, scoped_windows_flags
        flags = scoped_windows_flags(mode,stage,write=True) if scoped else None
        if flags:
            check = scoped_preflight(exe,stage,edits[0],runner,flags)
            report['preflight'] = check
            if emit:
                emit('Sandbox Windows', check)
            if check['status'] != 'passed':
                if configured_mode == 'unelevated':
                    mxc_flags = scoped_windows_flags('mxc',stage,write=True)
                    mxc_check = scoped_preflight(exe,stage,edits[0],runner,mxc_flags)
                    report['mxc_preflight'] = mxc_check
                    if emit:
                        emit('Sandbox Windows MXC', mxc_check)
                    if mxc_check['status'] == 'passed':
                        mode, flags, check = 'mxc', mxc_flags, mxc_check
                        report['windows_sandbox'] = mode
                if check['status'] != 'passed' and broader_read_consent and local_candidate is None:
                    for candidate in dict.fromkeys(('mxc', configured_mode)):
                        broad_check = workspace_write_preflight(exe,candidate,stage,runner)
                        report['fallback_preflight'] = broad_check
                        if emit:
                            emit('Sandbox Windows', broad_check)
                        if broad_check['status'] == 'passed':
                            mode, flags, check = candidate, None, broad_check
                            report['windows_sandbox'] = mode
                            report['sandbox_read_scope'] = 'host-readable; explicit authorization after disclosure'
                            break
                if check['status'] != 'passed':
                    report.update(status='blocked', reason=check['reason'])
                    return report,path
        if flags:
            report['sandbox_read_scope'] = 'restricted'
        # Confirm independent tests can start, with same Python interpreter and sandbox.
        # A red baseline is allowed (a feature may not exist yet), but discovery must work.
        baseline = test_run(exe,mode,stage,tests,runner,flags)
        report['baseline']=baseline
        if emit:
            emit('Tests initiaux', {k: baseline[k] for k in ('passed','test_count','returncode','infrastructure_error')})
        if baseline['test_count']<1 or baseline['infrastructure_error']:
            report.update(status='blocked',reason='Independent baseline could not run; no inference launched')
            return report,path
        inspect(stage,original,[])  # tests must not mutate any files
        if local_candidate is not None:
            name = edits[0]
            proposal = local_candidate(name, original[name])
            candidate = replace_once(original[name], proposal)
            compile(candidate, name, 'exec')
            (stage / name).write_bytes(candidate)
        else:
            report['admission']=admit(estimate)
            if emit:
                emit('Quota avant', report['admission'])
            if report['admission'].get('status')!='candidate_only':
                report.update(status='blocked',reason='Quota admission denied')
                return report,path
            task = ('Edit only these workspace files: '+', '.join(edits)+'. Read-only test and support files: '+', '.join(tests+includes)+'. '
                    'Do not alter tests, create extra files, access parent directories, use network/MCP/subagents, install dependencies, commit, push or deploy. '
                    'Make the smallest sufficient change. Independent tests will run afterward. Do not run tests yourself. '
                    'If blocked, report and stop. Task: '+prompt)
            args = [exe,'-a','never','exec','--json','--ignore-user-config','--skip-git-repo-check']
            args += flags if flags else ['--sandbox','workspace-write','-c','windows.sandbox='+json.dumps(mode),
                                         '-c','sandbox_workspace_write.network_access=false']
            from aieos_codex_session import disabled_mcp_flags, restricted_flags, safe_codex_stderr, verify_instructions
            args += restricted_flags()
            if scoped:
                verify_instructions(approved_instructions or {})
            try:
                args += disabled_mcp_flags(exe,stage)
            except ValueError as exc:
                report.update(status='blocked', reason=str(exc), mcp_preflight='blocked')
                return report,path
            report['mcp_preflight'] = 'passed'
            from aieos_models import codex_flags
            from aieos_codex import stream_turn
            image_flags = [part for path in images for part in ('--image', str(path))]
            args += codex_flags(model, effort) + image_flags + ['-']
            report.update(model=model, effort=effort)
            report.update(status='running',cloud_execution_attempted=True); save(path,report)
            p=stream_turn(args,task,stage,300,runner,emit)
            report['codex']=trace(p.stdout or '',p.returncode)
            if p.stderr: report['codex_stderr']=safe_codex_stderr(p.stderr)[-1500:]
            tr=report['codex']
            if tr['returncode']!=0 or not tr['turn_completed'] or tr['error_event']:
                report.update(status='needs_review',reason='Codex turn unsuccessful; no automatic retry')
                return report,path
        changed=inspect(stage,original,edits)
        if not changed:
            report.update(status='needs_review',reason='No source change')
            return report,path
        (job/'changes.diff').write_text(diff_text(original,changed),encoding='utf-8')
        report['changed_files']=list(sorted(changed))
        if emit:
            emit('Candidat modifié', {'files': report['changed_files']})
        report['candidate_sha256']={n:digest(b) for n,b in changed.items()}
        report['tests_after']=test_run(exe,mode,stage,tests,runner,flags)
        if emit:
            emit('Tests indépendants', {k: report['tests_after'][k] for k in ('passed','test_count','returncode')})
        if inspect(stage,original,edits)!=changed:
            raise ValueError('Files changed during independent tests')
        report['status']='candidate_tests_passed' if (report['tests_after']['passed'] and not report['tests_after']['infrastructure_error'] and report['tests_after']['test_count']==baseline['test_count']) else 'needs_review'
    except (OSError,ValueError,ImportError,subprocess.TimeoutExpired,SyntaxError) as exc:
        report.update(status='needs_review',error_type=type(exc).__name__,error=str(exc)[:1000])
    finally:
        try:
            report['originals_unchanged']=all((root/n).is_file() and not (root/n).is_symlink() and (root/n).read_bytes()==raw for n,raw in original.items())
        except OSError:
            report['originals_unchanged']=False
        if not report['originals_unchanged']: report['status']='needs_review'
        if report['cloud_execution_attempted']:
            try: report['quota_after']=admit(estimate)
            except Exception: report['quota_after']={'status':'unavailable'}
            if emit:
                emit('Quota après', report['quota_after'])
        report['finished_utc']=now(); save(path,report)
    return report,path

class Tests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.root=Path(t.name).resolve()
        (self.root/'main.py').write_text('x=1\n'); (self.root/'test_main.py').write_text('import unittest\n')
        self.calls=[]
        inventory = patch('aieos_codex_session.mcp_inventory',return_value={})
        inventory.start()
        self.addCleanup(inventory.stop)
    def fake(self,args,**kw):
        self.calls.append(args); cwd=Path(kw['cwd'])
        if 'login' in args: return subprocess.CompletedProcess(args,0,'Logged in using ChatGPT','')
        if 'sandbox' in args:
            return subprocess.CompletedProcess(args,0,'','Ran 1 test in 0.01s\n\nOK\n')
        (cwd/'main.py').write_text('x=2\n')
        return subprocess.CompletedProcess(args,0,'{"type":"turn.completed"}\n','')
    def go(self,approved=True,runner=None,admit=None):
        with patch(__name__+'.ROOT',self.root),patch.dict(os.environ,{},clear=True):
            return run('P',self.root,['main.py'],['test_main.py'],[],'change x',5,approved,
                       runner=runner or self.fake,finder=lambda _: 'codex',
                       admit=admit or (lambda _: {'status':'candidate_only'}),mode_reader=lambda:'unelevated')
    def test_approval(self):
        self.assertEqual(self.go(False)[0]['status'],'approval_required'); self.assertFalse(self.calls)
    def test_success(self):
        r,p=self.go(); self.assertEqual(r['status'],'candidate_tests_passed'); self.assertTrue(r['originals_unchanged']); self.assertEqual((self.root/'main.py').read_text(),'x=1\n'); self.assertTrue((p.parent/'changes.diff').is_file()); self.assertEqual(json.loads(p.read_text()),r)
    def test_quota_denial(self):
        r,_=self.go(admit=lambda _: {'status':'quota_blocked'}); self.assertEqual(r['status'],'blocked'); self.assertFalse(r['cloud_execution_attempted']); self.assertEqual(len(self.calls),2)
    def test_mcp_preflight_failure_prevents_exec(self):
        def fake(args, **kw):
            if 'exec' in args:
                self.fail('MCP preflight failure must prevent exec')
            return self.fake(args,**kw)
        with patch('aieos_codex_session.mcp_inventory',side_effect=ValueError('Prévol MCP bloqué.')):
            report,_ = self.go(runner=fake)
        self.assertEqual(report['status'],'blocked')
        self.assertEqual(report['mcp_preflight'],'blocked')
        self.assertFalse(report['cloud_execution_attempted'])
    def test_protected_test(self):
        def fake(args,**kw):
            p=self.fake(args,**kw)
            if 'exec' in args: (Path(kw['cwd'])/'test_main.py').write_text('changed')
            return p
        self.assertEqual(self.go(runner=fake)[0]['status'],'needs_review')
    def test_extra_file(self):
        def fake(args,**kw):
            p=self.fake(args,**kw)
            if 'exec' in args: (Path(kw['cwd'])/'extra.py').write_text('x=3')
            return p
        self.assertEqual(self.go(runner=fake)[0]['status'],'needs_review')
    def test_zero_tests(self):
        def fake(args,**kw):
            if 'sandbox' in args: return subprocess.CompletedProcess(args,0,'','Ran 0 tests in 0.01s\nOK\n')
            return self.fake(args,**kw)
        r,_=self.go(runner=fake); self.assertEqual(r['status'],'blocked'); self.assertFalse(r['cloud_execution_attempted'])
    def test_red_after(self):
        def fake(args,**kw):
            if 'sandbox' in args and (Path(kw['cwd'])/'main.py').read_text()=='x=2\n':
                return subprocess.CompletedProcess(args,1,'','Ran 1 test in 0.01s\nFAILED (failures=1)\n')
            return self.fake(args,**kw)
        r,_=self.go(runner=fake); self.assertEqual(r['status'],'needs_review'); self.assertFalse(r['tests_after']['passed'])
    def test_baseline_permission_failure(self):
        def fake(args,**kw):
            if 'sandbox' in args:
                (Path(kw['cwd'])/'leftover_fixture').mkdir()
                return subprocess.CompletedProcess(args,1,'','PermissionError: [Errno 13] denied\nRan 5 tests in 0.01s\nFAILED (errors=5)\n')
            return self.fake(args,**kw)
        r,_=self.go(runner=fake,admit=lambda _: self.fail('quota must not be read'))
        self.assertEqual(r['status'],'blocked')
        self.assertTrue(r['baseline']['infrastructure_error'])
        self.assertFalse(r['cloud_execution_attempted'])
        self.assertTrue(r['originals_unchanged'])
    def test_infrastructure_error_not_hidden_by_output_cap(self):
        def fake(args,**kw):
            return subprocess.CompletedProcess(args,1,'PermissionError: denied\n'+'x'*13000+'\nRan 5 tests in 0.01s\nFAILED (errors=5)\n','')
        result=test_run('codex','unelevated',self.root,['test_main.py'],fake)
        self.assertTrue(result['infrastructure_error'])
        self.assertNotIn('PermissionError',result['output'])
    def test_invalid_name(self):
        with self.assertRaises(ValueError): source_files(self.root,['../main.py'],['test_main.py'],[])
    def test_local_candidate_uses_restricted_tests_and_keeps_original(self):
        def fake(args, **options):
            self.assertIn('sandbox', args)
            self.assertIn('--permission-profile', args)
            self.calls.append(args)
            child = args[args.index('--') + 1:]
            if '-c' in child:
                return subprocess.CompletedProcess(args,0,'AIEOS_SCOPE_OK','')
            return subprocess.CompletedProcess(args,0,'','Ran 1 test in 0.01s\n\nOK\n')
        with patch(__name__+'.ROOT', self.root):
            report, path = run('P',self.root,['main.py'],['test_main.py'],[],'change x',None,True,
                               runner=fake,finder=lambda _: 'codex',mode_reader=lambda:'mxc',scoped=True,
                               local_candidate=lambda name, raw: {'before':'x=1', 'after':'x=2'})
        self.assertEqual(report['status'],'candidate_tests_passed')
        self.assertFalse(report['cloud_execution_attempted'])
        self.assertEqual(len(self.calls),3)
        self.assertEqual((self.root/'main.py').read_text(),'x=1\n')
        self.assertIn('+x=2',(path.parent/'changes.diff').read_text())
        with self.assertRaisesRegex(ValueError,'exactement une fois'):
            replace_once(b'x x', {'before':'x','after':'y'})
    def test_restricted_read_fallback_requires_disclosed_consent(self):
        def fake(args, **kw):
            self.calls.append(args)
            if 'login' in args:
                return subprocess.CompletedProcess(args,0,'Logged in using ChatGPT','')
            if 'sandbox' in args and '--permission-profile' in args:
                return subprocess.CompletedProcess(args,1,'','restricted read-only access requires mxc')
            if 'sandbox' in args:
                child = args[args.index('--') + 1:]
                if '-c' in child:
                    Path(child[-2]).write_text('ok',encoding='utf-8')
                    return subprocess.CompletedProcess(args,0,'AIEOS_WRITE_SCOPE_OK','')
                return subprocess.CompletedProcess(args,0,'','Ran 1 test in 0.01s\n\nOK\n')
            (Path(kw['cwd'])/'main.py').write_text('x=2\n')
            return subprocess.CompletedProcess(args,0,'{"type":"turn.completed"}\n','')
        with patch(__name__+'.ROOT', self.root), patch.dict(os.environ,{'OPENAI_API_KEY':'','CODEX_API_KEY':''}), \
             patch('aieos_codex_session.verify_instructions', return_value=None):
            common = dict(runner=fake, finder=lambda _: 'codex',
                          admit=lambda _: {'status':'candidate_only'},
                          mode_reader=lambda:'unelevated', scoped=True,
                          approved_instructions={})
            blocked, _ = run('P',self.root,['main.py'],['test_main.py'],[],'change x',5,True,
                             broader_read_consent=False, **common)
            self.assertEqual(blocked['status'],'blocked')
            self.assertFalse(blocked['cloud_execution_attempted'])
            self.assertNotIn('sandbox_read_scope', blocked)
            passed, _ = run('P',self.root,['main.py'],['test_main.py'],[],'change x',5,True,
                            broader_read_consent=True, **common)
            self.assertEqual(passed['status'],'candidate_tests_passed')
            self.assertIn('host-readable', passed['sandbox_read_scope'])
            self.assertEqual(passed['fallback_preflight']['status'],'passed')
            self.assertTrue(passed['originals_unchanged'])
    def test_unelevated_uses_verified_mxc_restricted_reads(self):
        def fake(args, **kw):
            if 'login' in args:
                return subprocess.CompletedProcess(args,0,'Logged in using ChatGPT','')
            if 'sandbox' in args and '--permission-profile' in args:
                if '-c' in args[args.index('--') + 1:]:
                    if 'windows.sandbox="unelevated"' in args:
                        return subprocess.CompletedProcess(args,1,'','restricted read-only access requires mxc')
                    return subprocess.CompletedProcess(args,0,'AIEOS_SCOPE_OK','')
                return subprocess.CompletedProcess(args,0,'','Ran 1 test in 0.01s\n\nOK\n')
            if 'sandbox' in args:
                return subprocess.CompletedProcess(args,0,'','Ran 1 test in 0.01s\n\nOK\n')
            (Path(kw['cwd'])/'main.py').write_text('x=2\n')
            return subprocess.CompletedProcess(args,0,'{"type":"turn.completed"}\n','')
        with patch(__name__+'.ROOT', self.root), patch.dict(os.environ,{'OPENAI_API_KEY':'','CODEX_API_KEY':''}), \
             patch('aieos_codex_session.verify_instructions', return_value=None):
            report, _ = run('P',self.root,['main.py'],['test_main.py'],[],'change x',5,True,
                            runner=fake,finder=lambda _: 'codex',admit=lambda _: {'status':'candidate_only'},
                            mode_reader=lambda:'unelevated',scoped=True,approved_instructions={})
        self.assertEqual(report['status'],'candidate_tests_passed')
        self.assertEqual(report['windows_sandbox_configured'],'unelevated')
        self.assertEqual(report['windows_sandbox'],'mxc')
        self.assertEqual(report['sandbox_read_scope'],'restricted')
        self.assertNotIn('fallback_preflight',report)

def main():
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest='cmd',required=True)
    sub.add_parser('self-test'); a=sub.add_parser('run')
    a.add_argument('--project',required=True); a.add_argument('--root',type=Path,default=ROOT)
    a.add_argument('--edit',action='append',required=True); a.add_argument('--test',action='append',required=True)
    a.add_argument('--include',action='append',default=[]); a.add_argument('--prompt',required=True)
    a.add_argument('--estimate',required=True,type=float); a.add_argument('--approve-codex',action='store_true')
    a.add_argument('--model')
    a.add_argument('--effort')
    args=p.parse_args()
    if args.cmd=='self-test': return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    try: r,path=run(args.project,args.root,args.edit,args.test,args.include,args.prompt,args.estimate,args.approve_codex,model=args.model,effort=args.effort)
    except (OSError,ValueError,ImportError,subprocess.TimeoutExpired) as exc: p.error(str(exc))
    print(json.dumps(r,indent=2,ensure_ascii=True)); print('receipt:',path)
    return 0 if r['status']=='candidate_tests_passed' else 1

if __name__=='__main__': raise SystemExit(main())

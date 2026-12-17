"""Local browser UI for existing AIEOS engines. Python 3.12 stdlib; no public service."""
import argparse
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs, quote
from zipfile import BadZipFile

import aieos_dashboard as core
import aieos_models as models
from aieos_attachments import IMAGES, PRIVATE_DIRS, extract, read_uploads
from aieos_conversations import Conversations, DATABASE
from aieos_local_agent import LocalProvider, assistant_text, response_meta
from aieos_memory import ProjectMemory, synthesis_messages
from aieos_orchestrator import Orchestrator, find_model, intent_for, recommend, scope_limits, token_estimate
from aieos_timeline import timeline

ROOT=Path(__file__).resolve().parent
ID=re.compile(r'[0-9a-f]{32}')
MAX_BODY=30 * 1024 * 1024
SKIP=PRIVATE_DIRS
ASSETS=ROOT/'web'


def file_inventory(root):
    root=Path(root).resolve(strict=True)
    rows=[]; visited=0
    for here,dirs,files in os.walk(root,followlinks=False):
        visited+=1
        if visited>100 or len(rows)>=200: break
        base=Path(here)
        dirs[:]=sorted(d for d in dirs if not d.startswith('.') and d.lower() not in SKIP and not core.SECRET.search(d)
                      and not (base/d).is_symlink() and not (base/d).is_junction()) if len(base.relative_to(root).parts)<2 else []
        for name in sorted(files):
            if name.startswith('.') or core.SECRET.search(name) or Path(name).suffix.lower() not in core.SUFFIXES: continue
            try: rows.extend(core.context_preview(root,[(base/name).relative_to(root).as_posix()]))
            except (ValueError,OSError): continue
            if len(rows)>=200: break
    return sorted(rows,key=lambda r:(r['path'].count('/'),r['path'].lower()))


def history(root=ROOT):
    rows=[]
    for kind,paths,key in [('mission',(root/'mission_receipts').glob('*.json'),'mission_id'),('plan',(root/'mission_plans').glob('*.json'),'plan_id'),('coding',(root/'coding_jobs').glob('*/receipt.json'),'job_id')]:
        for p in paths:
            try:
                d=json.loads(p.read_text(encoding='utf-8')); ident=d.get(key,'')
                if not isinstance(ident,str) or not ID.fullmatch(ident): continue
                rows.append(dict(kind=kind,id=ident,project=d.get('project'),status=d.get('status'),engine=d.get('engine',kind),created_utc=d.get('created_utc','')))
            except (OSError,ValueError,AttributeError): continue
    return sorted(rows,key=lambda r:str(r['created_utc']),reverse=True)[:100]


def report(kind,ident,root=ROOT):
    if not isinstance(ident,str) or not ID.fullmatch(ident): raise ValueError('Identifiant invalide')
    paths={'mission':root/'mission_receipts'/(ident+'.json'),'plan':root/'mission_plans'/(ident+'.json'),'coding':root/'coding_jobs'/ident/'receipt.json'}
    if kind not in paths: raise ValueError('Type invalide')
    p=paths[kind]; resolved=p.resolve(strict=True)
    if resolved!=p or not resolved.is_relative_to(root.resolve()): raise ValueError('Chemin non autorisé')
    d=json.loads(p.read_text(encoding='utf-8'))
    return {'report':d,'summary':core.summarize(d),'timeline':timeline(d)}


class State:
    def __init__(self, execution_lock):
        self.lock=threading.Lock()
        self.execution_lock=execution_lock
        self.busy=False; self.last=None; self.seq=0
    def snapshot(self):
        with self.lock: return {'busy':self.busy,'last':self.last,'seq':self.seq}
    def start(self,cmd):
        with self.lock:
            if self.busy: raise ValueError('Une mission est déjà en cours')
            self.busy=True;self.last=None;self.seq+=1
        def work():
            try:
                with self.execution_lock:
                    p=subprocess.run(cmd,cwd=ROOT,stdin=subprocess.DEVNULL,capture_output=True,text=True,encoding='utf-8',errors='replace',env={**os.environ,'PYTHONIOENCODING':'utf-8'},shell=False)
                data=core.parse_output(p.stdout)
                value={'returncode':p.returncode,'report':data,'timeline':timeline(data),'summary':core.summarize(data) or p.stdout or p.stderr,'raw':p.stdout+('\n'+p.stderr if p.stderr else '')}
            except Exception as e: value={'returncode':-1,'report':None,'summary':str(e),'raw':str(e)}
            with self.lock: self.last=value;self.busy=False
        threading.Thread(target=work,daemon=False).start()


def project_root(name):
    projects=core.load_projects()
    if name not in projects: raise ValueError('Projet inconnu')
    return Path(projects[name]).resolve(strict=True)


def command(body, catalog=None):
    mode=body.get('mode','auto'); project=body.get('project',''); root=project_root(project)
    def names(k):
        x=body.get(k,[])
        if not isinstance(x,list) or any(not isinstance(y,str) for y in x): raise ValueError('Liste de fichiers invalide')
        return x
    if mode in ('codex','coding') and body.get('approved') is not True: raise ValueError('Confirmation Codex requise')
    selected = body.get('model')
    if mode=='local' and not selected:
        raise ValueError('Sélectionne un modèle Ollama')
    flags = models.options(mode, selected, body.get('effort'), catalog or {'local':[], 'codex':[]})
    return core.mission_command(mode,project,root,body.get('prompt',''),names('files'),names('tests'),names('includes'),str(body.get('estimate','')),approved=body.get('approved') is True) + flags


class Server(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,address,handler,*, db=DATABASE, work_root=ROOT, local_context=None,
                 discovery=models.discover, orchestrator_options=None):
        if address[0] != '127.0.0.1':
            raise ValueError('AIEOS doit écouter sur 127.0.0.1.')
        self.catalog={'local':[], 'codex':[], 'errors':[]}
        self.catalog_times = {'local': 0, 'codex': 0}
        self.catalog_lock=threading.Lock()
        self.discovery = discovery
        self.project_lock = threading.Lock()
        self.work_root = Path(work_root)
        self.sessions = Conversations(db)
        self.memory = ProjectMemory(self.sessions)
        self.orchestrator = Orchestrator(self.sessions, root=work_root, catalog=self.models,
                                         local_context=local_context, project_memory=self.memory,
                                         **(orchestrator_options or {}))
        self.state = State(self.orchestrator.execution_lock)
        super().__init__(address,handler)
        self.token=secrets.token_hex(32)
        self.host=f'127.0.0.1:{self.server_port}'
        try:
            self.orchestrator.start()
        except BaseException:
            super().server_close()
            raise

    def models(self, *, local=True, codex=True, refresh=False):
        with self.catalog_lock:
            stamp = time.monotonic()
            keys = [key for key, enabled in [('local',local),('codex',codex)] if enabled]
            needed = [key for key in keys if refresh or not self.catalog_times[key] or stamp - self.catalog_times[key] > 30]
            if needed:
                found = self.discovery(local='local' in needed, codex='codex' in needed)
                for key in needed:
                    self.catalog[key] = found[key]
                    self.catalog_times[key] = stamp
                self.catalog['errors'] = found.get('errors', [])
            return dict(self.catalog)

    def server_close(self):
        super().server_close()
        self.orchestrator.stop()

    def recall(self, body):
        project = body['project']
        root = project_root(project)
        query = body.get('query','')
        rows = self.memory.find(project, root, query, limit=4 if query else 40,
                                offset=max(0, int(body.get('offset',0))))
        result = {'rows':rows, 'answer':None, 'local_calls':0, 'cloud_calls':0}
        if not query or not rows or body.get('synthesize') is not True:
            return result
        catalog = self.models(codex=False)
        model = find_model(catalog,'local',body.get('model') or None,body.get('effort') or None)
        if model is None:
            raise ValueError('Aucun modèle Ollama local disponible.')
        messages = synthesis_messages(query,rows)
        budget = sum(token_estimate(m['content']) for m in messages)
        context = min(4096,model.get('context') or 4096)
        if budget + 640 > context:
            raise ValueError('Le contexte de mémoire dépasse la fenêtre du modèle sélectionné.')
        effort = body.get('effort') or ('off' if 'off' in model['efforts'] else None)
        provider = LocalProvider(model['model'],effort,num_ctx=context,verified=True)
        with self.orchestrator.execution_lock:
            reply = provider.stream_chat(messages,[],predict=480,on_delta=lambda _:None)
        meta = response_meta(reply)
        answer = assistant_text(model['model'],reply.get('message') or {})
        cited = {int(value) for value in re.findall(r'\[(\d{1,18})\]',answer)}
        result.update(local_calls=1, model=model['model'], input_tokens=reply.get('prompt_eval_count'),
                      output_tokens=reply.get('eval_count'), estimated_prompt_tokens=budget)
        current = self.memory.find(project,root,query,limit=4)
        if {row['id'] for row in current} != {row['id'] for row in rows}:
            result.update(rows=current, warning='Les souvenirs ont changé pendant la synthèse. Relancez la recherche.')
        elif not reply.get('done') or meta['done_reason'] not in ('stop',None) or meta['tool_calls'] or not answer:
            result['warning'] = 'Synthèse locale incomplète. Consultez les sources.'
            result['partial'] = answer
        elif not cited or cited - {row['id'] for row in rows}:
            result['warning'] = 'La synthèse ne cite pas uniquement des souvenirs disponibles. À vérifier.'
            result['partial'] = answer
        else:
            result['answer'] = answer
        return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self,status,body,mime='application/json; charset=utf-8',download=None):
        raw = body if isinstance(body, bytes) else (
            body.encode('utf-8') if isinstance(body,str) else json.dumps(body,ensure_ascii=True).encode('utf-8'))
        self.send_response(status)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(len(raw)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "img-src blob: 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if download:
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''"+quote(download,safe=''))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass
    def authorized(self): return hmac.compare_digest(self.headers.get('X-AIEOS-Token',''),self.server.token)
    def check(self):
        if self.headers.get('Host')!=self.server.host: self.send(403,{'error':'Host refusé'});return False
        if self.path.startswith('/api/') and not self.authorized(): self.send(403,{'error':'Jeton local requis'});return False
        if self.command=='POST' and (self.headers.get('Origin')!=f'http://{self.server.host}' or self.headers.get_content_type()!='application/json'):
            self.send(403,{'error':'Origine ou type refusé'});return False
        return True
    def do_GET(self):
        if not self.check():return
        u=urlsplit(self.path);q=parse_qs(u.query);get=lambda k:q.get(k,[''])[0]
        try:
            if u.path=='/':
                page = (ASSETS/'index.html').read_text(encoding='utf-8')
                self.send(200,page.replace('__TOKEN__',self.server.token),'text/html; charset=utf-8')
                return
            if u.path in ('/app.css','/app.js'):
                asset = ASSETS/u.path[1:]
                mime = 'text/css' if asset.suffix == '.css' else 'text/javascript'
                self.send(200,asset.read_bytes(),mime+'; charset=utf-8')
                return
            if u.path=='/api/projects': d=core.load_projects()
            elif u.path=='/api/models':
                d=self.server.models(local=get('provider') != 'codex', codex=get('provider') != 'local',
                                     refresh=get('refresh') == '1')
            elif u.path=='/api/conversations':
                d=self.server.sessions.list(get('q') or '')
            elif u.path=='/api/conversation':
                c=self.server.sessions.conversation(get('id'))
                d={'id':c['id'], 'project':c['project'], 'title':c['title'],
                   'turns':self.server.sessions.turns(c['id'])}
                if d['turns']:
                    latest=d['turns'][-1]
                    latest['interrupt_state']=self.server.orchestrator.interrupt_state(latest['id'])
            elif u.path=='/api/latest':
                d=self.server.sessions.latest(get('conversation'))
                if d:
                    d['interrupt_state']=self.server.orchestrator.interrupt_state(d['id'])
            elif u.path=='/api/events':
                turn=get('turn')
                self.server.sessions.turn(turn)
                after=max(0,int(get('after') or 0))
                d=self.server.sessions.events(turn, after, 8 if get('wait')=='1' else 0)
            elif u.path=='/api/attachment':
                upload = self.server.sessions.upload(get('id'))
                mime=upload['mime'] if upload['mime'] in IMAGES.values() else None
                self.send(200,upload['data'],mime or 'application/octet-stream',
                          download=upload['name'] if not mime else None)
                return
            elif u.path=='/api/status': d=self.server.state.snapshot()
            elif u.path=='/api/files': d=file_inventory(project_root(get('project')))
            elif u.path=='/api/history': d=history(self.server.work_root)
            elif u.path=='/api/report': d=report(get('kind'),get('id'),self.server.work_root)
            elif u.path=='/api/capabilities': d=core.capability_inventory(project_root(get('project')))
            elif u.path=='/api/diff':
                ident=get('id');report('coding',ident,self.server.work_root); p=self.server.work_root/'coding_jobs'/ident/'changes.diff'
                if p.resolve(strict=True)!=p:raise ValueError('Diff non autorisé')
                d={'diff':p.read_text(encoding='utf-8')}
            else:self.send(404,{'error':'Route inconnue'});return
            self.send(200,d)
        except (ValueError,OSError,TypeError,KeyError,AttributeError) as e:self.send(400,{'error':str(e)})
    def do_POST(self):
        if not self.check():return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=MAX_BODY:raise ValueError('Taille de requête invalide')
            self.connection.settimeout(30)
            b=json.loads(self.rfile.read(length))
            if not isinstance(b,dict):raise ValueError('Objet JSON requis')
            s=self.server.state
            if self.path=='/api/preview': d=core.context_preview(project_root(b['project']),b['files'])
            elif self.path=='/api/attachment/preview':
                name, _, mime, raw = read_uploads([b['attachment']])[0]
                if mime:
                    raise ValueError('Utilisez l’aperçu d’image du navigateur.')
                try:
                    d={'text':extract(name,raw)}
                except (BadZipFile, KeyError, SyntaxError, OSError, subprocess.TimeoutExpired) as exc:
                    raise ValueError('Le document ne fournit pas d’aperçu lisible.') from exc
            elif self.path=='/api/project':
                with self.server.project_lock:
                    if s.snapshot()['busy']:raise ValueError('Mission active')
                    d=core.register_project(b['name'],b['path'])
            elif self.path=='/api/conversation':
                d={'id': self.server.sessions.create(b['project'], project_root(b['project']))}
            elif self.path=='/api/conversation/rename':
                self.server.sessions.rename(b['id'], b['title'])
                d={'updated':True}
            elif self.path=='/api/conversation/delete':
                if b.get('confirmed') is not True:
                    raise ValueError('Confirmez la suppression de la conversation.')
                self.server.sessions.delete(b['id'])
                d={'deleted':True}
            elif self.path=='/api/memory':
                d=self.server.recall(b)
            elif self.path=='/api/memory/save':
                d={'id':self.server.memory.save(b['project'],project_root(b['project']),b)}
            elif self.path=='/api/memory/delete':
                if b.get('confirmed') is not True:
                    raise ValueError('Confirmez la suppression du souvenir.')
                self.server.memory.delete(b['project'],project_root(b['project']),b['id'])
                d={'deleted':True}
            elif self.path=='/api/turn':
                d={'id': self.server.orchestrator.submit(b['conversation'], b)}
            elif self.path=='/api/stop':
                self.server.orchestrator.interrupt_turn(b['id'])
                d={'updated':True}
            elif self.path=='/api/authorize':
                if not isinstance(b.get('approved'),bool):
                    raise ValueError('Décision explicite requise.')
                self.server.sessions.authorize(b['id'],cancel=not b['approved'],open_native=b.get('open_native') is True)
                d={'updated':True}
            elif self.path=='/api/recommend':
                mode = b.get('mode', 'auto')
                prompt = b.get('prompt', '')
                if not isinstance(prompt, str):
                    raise ValueError('Message invalide.')
                attachments = b.get('attachments', [])
                previews = [(n,'',IMAGES.get(Path(n).suffix.lower()),None) for n in attachments]
                intent = intent_for(b, previews)
                catalog = self.server.models(local=True, codex=not scope_limits(prompt)[0] and mode in ('codex','coding'))
                route = recommend({**b,'intent':intent},catalog,previews)
                if mode == 'auto' and intent in ('project','complex','local_edit','project_search','deterministic') and not b.get('files'):
                    if route['engine'] == 'local':
                        route['reason'] = 'Le moteur sera choisi à l’envoi selon les sources nécessaires.'
                d={**route,'intent':intent,'tokens':token_estimate(prompt)}
            elif self.path=='/api/run':
                if b.get('mode') in ('codex','coding'):
                    raise ValueError('Autorisez les missions Codex depuis la conversation.')
                s.start(command(b,self.server.catalog));d={'started':True}
            elif self.path=='/api/run-plan':s.start(core.plan_command(b['id'],b.get('synthesis',''),b.get('retry','')));d={'started':True}
            elif self.path=='/api/quota':s.start(core.argv('aieos.py','quota'));d={'started':True}
            else:self.send(404,{'error':'Route inconnue'});return
            self.send(200,d)
        except (ValueError,OSError,TypeError,KeyError,AttributeError) as e:self.send(400,{'error':str(e)})


class Tests(unittest.TestCase):
    def test_inventory(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();(root/'README.md').write_text('ok');(root/'secret.txt').write_text('no');(root/'coding_jobs').mkdir();(root/'coding_jobs'/'main.py').write_text('no');self.assertEqual([r['path'] for r in file_inventory(root)],['README.md'])
    def test_invalid_id(self):
        with self.assertRaises(ValueError):report('mission','../secret')
    def test_no_cloud_without_approval(self):
        from unittest.mock import patch
        with patch(__name__+'.project_root',return_value=ROOT):
            with self.assertRaises(ValueError):command({'mode':'codex','project':'P','approved':False})
    def test_http(self):
        import tempfile
        from urllib.request import urlopen,Request
        from urllib.error import HTTPError
        with tempfile.TemporaryDirectory() as folder:
            server=Server(('127.0.0.1',0),Handler,db=Path(folder)/'test.sqlite3',work_root=Path(folder))
            t=threading.Thread(target=server.serve_forever);t.start();base='http://'+server.host
            try:
                self.assertIn(b'Nouvelle conversation',urlopen(base).read())
                with self.assertRaises(HTTPError) as ctx:urlopen(base+'/api/status')
                self.assertEqual(ctx.exception.code,403)
                req=Request(base+'/api/status',headers={'X-AIEOS-Token':server.token});self.assertFalse(json.load(urlopen(req))['busy'])
                req=Request(base+'/api/quota',data=b'{}',headers={'X-AIEOS-Token':server.token,'Content-Type':'application/json','Origin':'http://evil.invalid'})
                with self.assertRaises(HTTPError) as ctx:urlopen(req)
                self.assertEqual(ctx.exception.code,403)
            finally:server.shutdown();server.server_close();t.join()


def doctor():
    from aieos_codex_binary import resolve_codex
    from langgraph.checkpoint.sqlite import SqliteSaver  # Verify the web runtime dependency.

    databases = {}
    for name in ('aieos_conversations.sqlite3', 'aieos_graph.sqlite3', 'aieos_feedback.sqlite3'):
        path = ROOT / name
        if not path.is_file():
            databases[name] = 'absente'
            continue
        try:
            db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2)
            try:
                healthy = db.execute('PRAGMA quick_check').fetchall() == [('ok',)]
                databases[name] = 'ok' if healthy else 'intégrité à vérifier'
            finally:
                db.close()
        except sqlite3.Error:
            databases[name] = 'lecture impossible'
    catalog = models.discover(codex=False)
    print(json.dumps({'python':sys.version.split()[0], 'langgraph_sqlite':bool(SqliteSaver),
                      'codex_detecte':bool(resolve_codex()), 'ollama':catalog, 'bases':databases},
                     ensure_ascii=True, indent=2))
    return int(any(value not in ('ok', 'absente') for value in databases.values()))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',nargs='?',default='serve',choices=['serve','self-test','doctor']);p.add_argument('--port',type=int,default=8765);p.add_argument('--no-browser',action='store_true')
    p.add_argument('--local-context', type=int, choices=(4096,8192,16384), help='Fenêtre fixe (par défaut, adaptative)')
    a=p.parse_args()
    if a.command=='self-test':return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful() else 1
    try:
        if a.command == 'doctor':
            return doctor()
        server = Server(('127.0.0.1', a.port), Handler, local_context=a.local_context)
    except (OSError, ValueError, sqlite3.Error, ImportError) as exc:
        p.exit(1, f'AIEOS ne peut pas démarrer sur le port {a.port}. {exc}\n')
    url = 'http://' + server.host
    print('AIEOS : '+url+' — Ctrl+C pour fermer (après la mission active).',flush=True)
    try:
        if not a.no_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:print('\nArrêt demandé. Une mission active doit se terminer avant la sortie.')
    finally:server.server_close()
    return 0

if __name__=='__main__':raise SystemExit(main())

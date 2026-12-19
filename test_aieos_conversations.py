"""Integration tests for the conversation web server with offline providers."""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
import zipfile
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from aieos_attachments import archive_members, extract
from aieos_codex import stream_turn
from aieos_codex_session import DISABLED_FEATURES, text_session
from aieos_conversations import Conversations
from aieos_graph import example
from aieos_local_agent import LocalProvider
from aieos_web import Handler, Server


THREAD = 'ad38c9d2-cf28-43f4-9da6-89606673992e'
PNG = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMB/6FmYCQ'
       'AAAAASUVORK5CYII=')


def attachment(name, raw):
    return {'name': name, 'data': base64.b64encode(raw).decode()}


def archive(entries):
    target = io.BytesIO()
    with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as writer:
        for name, text in entries:
            writer.writestr(name, text)
    return target.getvalue()


class FakeProvider:
    def __init__(self, calls, gate, model, effort, **_):
        self.calls = calls
        self.gate = gate
        self.model = model
        self.effort = effort

    def chat(self, messages, tools, **_):
        self.calls.append(messages[-1])
        user = messages[-1]['content']
        if 'Pause volontaire' in user:
            self.gate.wait(4)
        answer = 'Réponse locale aux éléments fournis.'
        if 'Analyser le premier module' in user:
            answer = 'Résultat dépendance A.'
        elif 'Croiser les résultats' in user:
            answer = 'Synthèse B.'
        elif 'rappelle' in user:
            answer = 'Contexte reçu.' if any('Projet Tilleul' in m['content'] for m in messages) else 'Contexte absent.'
        return {'done': True, 'done_reason': 'stop', 'prompt_eval_count': 235,
                'eval_count': 10, 'message': {'content': answer}}


class ProductionRoutingTests(unittest.TestCase):
    def test_specializations_and_manual_choice(self):
        from aieos_orchestrator import find_model, recommend
        names = ('qwen3:4b', 'qwen3.5:4b', 'nemotron-3-nano:4b')
        catalog = {'local':[{'model':name, 'vision':name == names[1],
                             'completion':True, 'efforts':[]} for name in names], 'codex':[]}
        self.assertEqual(find_model(catalog, 'local', None)['model'], names[2])
        self.assertEqual(find_model(catalog, 'local', None, vision=True)['model'], names[1])
        self.assertEqual(find_model(catalog, 'local', names[0])['model'], names[0])
        edit = {'prompt':'Corrige main.py sur une copie protégée', 'files':['main.py'],
                'tests':['test_main.py'], 'source_bytes':256}
        self.assertEqual(recommend(edit, catalog)['model'], names[1])
        catalog['local'].pop(1)
        self.assertEqual(recommend(edit, catalog)['model'], names[2])


class ConversationsTest(unittest.TestCase):
    def test_automatic_project_memory_stays_out_of_cloud_handoff(self):
        with self.running():
            conv = self.conversation()
            number = self.server.memory.save('Démo',self.root,{
                'topic':'rétention télémétrie','body':'Intervalle de rétention télémétrie = SARRASIN-17.',
                'source':'note fictive approuvée','category':'semantic','evidence':'verified','confirmed':True})
            self.turn(conv,'Quelle est notre décision de rétention télémétrie ?',files=['module.py'])
            row=self.wait_for(conv,'completed')
            self.assertEqual(row['result']['memory_context'],[number])
            self.assertIn('SARRASIN-17',self.calls[-1]['content'])
            self.assertFalse(row['result']['escalation_available'])
            self.turn(conv,'Analyse l’architecture complexe de ce projet en reprenant le résultat précédent.',
                      files=['module.py'],estimate=5)
            cloud=self.wait_for(conv,'approval_required')
            self.assertNotIn('SARRASIN-17',cloud['request']['prompt'])
            self.assertNotIn('Résultat précédent à vérifier',cloud['request']['prompt'])
            self.assertEqual(self.cloud_calls,[])

    def test_conversation_preserves_roles_when_topic_changes(self):
        observed = []
        base_chat = FakeProvider.chat

        def capture(provider, messages, tools, **options):
            observed.append(messages)
            return base_chat(provider, messages, tools, **options)

        with patch.object(FakeProvider, 'chat', capture), self.running():
            conv = self.conversation()
            self.turn(conv, 'Réponds uniquement avec le mot tilleul.')
            self.wait_for(conv, 'completed')
            self.turn(conv, 'Explique-moi le fonctionnement des marées.')
            self.wait_for(conv, 'completed')
        self.assertEqual([m['role'] for m in observed[-1]], ['system','user','assistant','user'])
        self.assertEqual(observed[-1][1]['content'], 'Réponds uniquement avec le mot tilleul.')
        self.assertEqual(observed[-1][-1]['content'], 'Explique-moi le fonctionnement des marées.')

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.db = self.root / 'conversations.sqlite3'
        (self.root / 'README.md').write_text('Projet Tilleul\nDeuxième ligne\n', encoding='utf-8')
        (self.root / 'module.py').write_text('answer = 42\n', encoding='utf-8')
        self.calls = []
        self.cloud_calls = []
        self.quota_remaining = 80
        self.vision = False
        self.gate = threading.Event()
        self.plan_calls = []
        self.instruction_scope = {}
        self.opened_threads = []

    def discovery(self, **_):
        return {
            'local': [{'model': 'demo-local', 'efforts': ['off','on'], 'completion': True,
                       'tools': True, 'vision': self.vision, 'context': 8192, 'digest': 'sha1'}],
            'codex': [{'model': 'demo-codex', 'efforts': ['low','high'], 'default': True,
                       'vision': True, 'context': 128000}],
            'errors': [],
        }

    def codex(self, project, root, filename, prompt, estimate, approve, **options):
        from aieos_graph import admission
        self.cloud_calls.append((project, root, filename, prompt, approve, options))
        before = admission(options['reader'](), estimate, reserve=options['reserve'])
        options['emit']('Quota avant', before)
        if before['status'] != 'candidate_only':
            return {'status': 'blocked', 'cloud_execution_attempted': False, 'admission': before,
                    'reason': before['reason']}
        options['emit']('codex_line', json.dumps({'type': 'thread.started', 'thread_id': THREAD}))
        options['emit']('codex_line', json.dumps({'type': 'item.completed', 'item':
                        {'type':'command_execution', 'command': 'cat actual.txt', 'exit_code':0}}))
        options['emit']('codex_line', json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 50}}))
        return {'status': 'completed_unverified', 'answer': 'Réponse Codex simulée.',
                'thread_id': THREAD, 'admission': before, 'cloud_execution_attempted': True,
                'usage': {'input_tokens': 50}}

    def planner(self, goal, metadata, **options):
        self.plan_calls.append((goal, metadata, options))
        return {'tasks': [
            {'id': 'T1', 'engine': 'local', 'goal': 'Analyser le premier module',
             'acceptance': 'Identifier le résultat', 'files': ['module.py'], 'depends_on': []},
            {'id': 'T2', 'engine': 'local', 'goal': 'Croiser les résultats',
             'acceptance': 'Conserver les constats', 'files': ['README.md'], 'depends_on': ['T1']},
        ]}, {'input_tokens': 200, 'output_tokens': 60}

    @contextmanager
    def running(self):
        with (
            patch('aieos_web.core.load_projects', return_value={'Démo':str(self.root)}),
            patch('aieos_orchestrator.instruction_scope', side_effect=lambda: dict(self.instruction_scope)),
            patch('aieos_codex_session.instruction_scope', side_effect=lambda: dict(self.instruction_scope)),
        ):
            server = Server(('127.0.0.1', 0), Handler, db=self.db, work_root=self.root,
                            discovery=self.discovery,
                            orchestrator_options={'provider': lambda *a, **k: FakeProvider(self.calls, self.gate, *a, **k),
                                                  'quota': lambda: example(self.quota_remaining),
                                                  'codex': self.codex, 'planner': self.planner,
                                                  'native_opener': self.opened_threads.append})
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            self.server = server
            try:
                yield
            finally:
                self.gate.set()
                server.shutdown()
                server.server_close()
                thread.join()

    def api(self, path, payload=None, *, headers=None):
        url = 'http://' + self.server.host + '/api/' + path
        default = {'X-AIEOS-Token': self.server.token, 'Origin': 'http://' + self.server.host,
                   'Content-Type': 'application/json'}
        request = Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                          headers=headers if headers is not None else default)
        with urlopen(request, timeout=5) as response:
            if response.headers.get_content_type() != 'application/json':
                return response.read()
            return json.load(response)

    def conversation(self):
        return self.api('conversation', {'project':'Démo'})['id']

    def test_edit_search_rename_and_confirmed_delete(self):
        with self.running():
            preview = attachment('notes.zip', archive([('notes.txt', 'Texte local de test')]))
            self.assertIn('Texte local de test', self.api('attachment/preview', {'attachment':preview})['text'])
            ident = self.conversation()
            other = self.conversation()
            upload = attachment('demo.txt', b'shared content')
            original = self.turn(ident, 'Explique la flore.', mode='local', attachments=[upload])
            self.wait_for(ident, 'completed')
            edited = self.turn(ident, 'Explique les roses.', mode='local', edited_from=original)
            self.wait_for(ident, 'completed')
            turns = self.api('conversation?id=' + ident)['turns']
            self.assertEqual([t['id'] for t in turns], [original, edited])
            self.assertEqual(turns[-1]['request']['history_before'], turns[0]['ordinal'])
            with self.assertRaises(HTTPError):
                self.turn(other, 'Impossible de modifier ce message.', edited_from=original)
            self.turn(other, 'Autre conversation.', mode='local', attachments=[upload])
            self.wait_for(other, 'completed')
            self.api('conversation/rename', {'id':ident, 'title':'Édition flórale'})
            self.assertEqual(self.api('conversations?q=edition')[0]['id'], ident)
            self.assertEqual(self.api('conversations?q=roses')[0]['id'], ident)
            with self.assertRaises(HTTPError):
                self.api('conversation/delete', {'id':ident})
            self.api('conversation/delete', {'id':ident, 'confirmed':True})
            self.assertEqual(self.api('conversations?q=edition'), [])
            remaining = self.api('conversation?id=' + other)['turns'][0]['attachments'][0]['id']
            self.assertEqual(self.api('attachment?id=' + remaining), b'shared content')

    def test_read_only_regeneration_requires_fresh_quota_and_approval(self):
        with self.running():
            ident = self.conversation()
            source = self.turn(ident, 'Analyse ces sources.', mode='codex', files=['module.py'], estimate=5)
            with self.assertRaises(HTTPError):
                self.api('conversation/delete', {'id':ident, 'confirmed':True})
            self.api('authorize', {'id':source, 'approved':True, 'open_native':True})
            self.wait_for(ident, 'completed')
            first = self.api('conversation?id=' + ident)['turns'][0]['result']
            self.assertGreater(first['context_metrics']['sources_estimated_tokens'], 0)
            self.assertEqual(first['usage']['input_tokens'], 50)
            self.assertEqual(self.opened_threads, [THREAD])
            self.assertNotIn('Fichiers projet autorisés', self.cloud_calls[-1][3])
            retry = self.turn(ident, '', regenerate_from=source)
            self.wait_for(ident, 'approval_required')
            self.assertEqual(len(self.cloud_calls), 1)
            self.api('authorize', {'id':retry, 'approved':False})
            self.wait_for(ident, 'cancelled')
            (self.root / 'module.py').write_text('answer = 50\n', encoding='utf-8')
            with self.assertRaises(HTTPError):
                self.turn(ident, '', regenerate_from=source)

    def test_coding_turn_cannot_be_regenerated(self):
        (self.root / 'test_module.py').write_text('import unittest\n', encoding='utf-8')
        with self.running():
            ident = self.conversation()
            coding = self.turn(ident, 'Corrige la constante.', mode='coding', files=['module.py'],
                               tests=['test_module.py'], estimate=5)
            self.api('authorize', {'id':coding,'approved':False})
            self.wait_for(ident, 'cancelled')
            with self.assertRaises(HTTPError):
                self.turn(ident, '', regenerate_from=coding)

    def test_ollama_stop_closes_the_stream_before_final_output(self):
        ready, first_chunk, disconnected = threading.Event(), threading.Event(), threading.Event()
        callbacks, outcomes = [], []

        class Stream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"done":false,"message":{"content":"Fragment"}}\n')
                self.wfile.flush()
                first_chunk.set()
                self.connection.settimeout(4)
                try:
                    eof = self.connection.recv(1) == b''
                except ConnectionResetError:
                    # Windows can signal a peer reset when a streamed response is still in flight.
                    eof = True
                if eof:
                    disconnected.set()

        def register(callback):
            callbacks.append(callback)
            if callback:
                ready.set()

        def generate():
            provider = LocalProvider('test-local', verified=True)
            outcomes.append(provider.stream_chat([], [], predict=32, on_delta=lambda _:None, interrupt=register))

        server = ThreadingHTTPServer(('127.0.0.1', 0), Stream)
        serving = threading.Thread(target=server.serve_forever)
        serving.start()
        worker = threading.Thread(target=generate)
        try:
            with patch('aieos.OLLAMA_PORT', server.server_port):
                worker.start()
                self.assertTrue(ready.wait(3) and first_chunk.wait(3))
                callbacks[0]()
                self.assertTrue(disconnected.wait(2))
                worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(outcomes[0]['done_reason'], 'cancelled')
                self.assertIsNone(callbacks[-1])
        finally:
            worker.join(5)
            server.shutdown()
            server.server_close()
            serving.join()

    def turn(self, conversation, prompt, **options):
        body = {'id': uuid.uuid4().hex, 'conversation': conversation, 'prompt': prompt, **options}
        return self.api('turn', body)['id']

    def wait_for(self, conversation, status):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            rows = self.api('conversation?id=' + conversation)['turns']
            if rows[-1]['status'] == status:
                return rows[-1]
            if rows[-1]['status'] in ('completed', 'needs_review', 'interrupted') and rows[-1]['status'] != status:
                self.fail(rows[-1])
            time.sleep(.04)
        self.fail(rows)

    def test_deterministic_original_and_restart(self):
        with self.running():
            conv = self.conversation()
            text = '  Lis la première ligne de README.md.  '
            turn = self.turn(conv, text)
            row = self.wait_for(conv, 'completed')
            self.assertEqual(row['request']['prompt'], text)
            self.assertEqual(row['request']['route']['engine'], 'python')
            self.assertEqual(row['result']['answer'], 'Projet Tilleul')
            self.assertEqual(row['result']['efficiency']['python_calls_avoided'], 1)
            self.assertEqual(row['result']['efficiency']['llm_calls_observed'], 0)
            self.assertFalse(self.calls)
            self.assertIn('Lecture', [e['kind'] for e in self.api('events?turn=' + turn)])
        self.gate.clear()
        with self.running():
            previous = self.api('conversation?id=' + conv)['turns'][-1]
            self.assertEqual(previous['id'], turn)
            self.turn(conv, 'rappelle le résultat précédent')
            self.assertEqual(self.wait_for(conv, 'completed')['result']['answer'], 'Contexte reçu.')
            self.assertTrue((self.root / 'aieos_graph.sqlite3').is_file())

    def test_local_usage_and_in_flight_events(self):
        with self.running():
            conv = self.conversation()
            turn = self.turn(conv, 'Pause volontaire')
            end = time.monotonic() + 4
            while not self.calls and time.monotonic() < end:
                time.sleep(.02)
            self.assertTrue(self.calls)
            self.assertEqual(self.wait_for(conv, 'running')['status'], 'running')
            events = self.api('events?turn=' + turn)
            self.assertIn('Moteur', [e['kind'] for e in events])
            self.assertNotIn('Tokens observés', [e['kind'] for e in events])
            self.gate.set()
            self.wait_for(conv, 'completed')
            later = self.api(f"events?turn={turn}&after={events[-1]['id']}")
            self.assertTrue(any(e['kind'] == 'Tokens observés' and e['data']['input_tokens'] == 235 for e in later))

    def test_attachment_records_and_deduplicates_submission(self):
        with self.running():
            conv = self.conversation()
            item = attachment('ventes.csv', b'a,b\n1,2\n3,"two\nlines"\n')
            body = {'id':uuid.uuid4().hex, 'conversation':conv, 'prompt':'Compte les lignes',
                    'attachments':[item]}
            turn = self.api('turn', body)['id']
            self.assertEqual(self.api('turn', body)['id'], turn)
            row = self.wait_for(conv, 'completed')
            self.assertIn('2 lignes de données', row['result']['answer'])
            self.assertEqual(self.api('attachment?id=' + row['attachments'][0]['id']), base64.b64decode(item['data']))
            self.assertEqual(len(self.api('conversation?id=' + conv)['turns']), 1)
            with self.assertRaises(HTTPError):
                self.api('turn', {**body, 'prompt':'Un autre contenu'})
            with self.assertRaises(HTTPError):
                self.api('attachment?id=' + row['attachments'][0]['id'], headers={})

    def test_vision_checked_before_inference(self):
        with self.running():
            conv = self.conversation()
            photo = {'name':'capture.png', 'data':PNG}
            self.turn(conv, 'Décris cette image', attachments=[photo])
            row = self.wait_for(conv, 'needs_review')
            self.assertIn('compatible avec les images', row['result']['reason'])
            self.assertEqual(self.calls, [])
            self.vision = True
            self.api('models?provider=local&refresh=1')
            self.turn(conv, 'Décris cette image', attachments=[photo])
            self.wait_for(conv, 'completed')
            self.assertEqual(self.calls[-1]['images'], [PNG])

    def test_long_prompt_and_attachment_cache(self):
        with self.running():
            conv = self.conversation()
            original = 'Réponds en français.\n' + (('Élément à analyser, garder les références.\n') * 320) + 'FIN EXACTE'
            turn = self.turn(conv, original)
            row = self.wait_for(conv, 'completed')
            self.assertGreater(len(original), 12000)
            self.assertEqual(row['request']['prompt'], original)
            self.assertTrue(any('FIN EXACTE' in call['content'] for call in self.calls))
            self.assertIn('Compression', [e['kind'] for e in self.api('events?turn=' + turn)])
            item = attachment('document.txt', b'Registre de notes. ' * 300)
            self.turn(conv, 'Résume ce document', attachments=[item])
            self.wait_for(conv, 'completed')
            turn = self.turn(conv, 'Résume ce document', attachments=[item])
            cached = self.wait_for(conv, 'completed')
            self.assertTrue(any('analyse réutilisée' in e['detail'] for e in self.api('events?turn=' + turn)))
            self.assertGreaterEqual(cached['result']['efficiency']['cache_hits'], 1)

    def test_local_plan_passes_real_dependency_output(self):
        with self.running():
            conv = self.conversation()
            turn = self.turn(conv, 'Audit de l’architecture et vérification des dépendances',
                             files=['README.md','module.py'])
            row = self.wait_for(conv, 'completed')
            self.assertEqual(row['result']['answer'], 'Synthèse B.')
            self.assertEqual(row['result']['tasks'][1]['depends_on'], ['T1'])
            self.assertTrue(any('Résultat dépendance A.' in message['content'] for message in self.calls))
            events = self.api('events?turn=' + turn)
            self.assertIn('Planification', [e['kind'] for e in events])
            saved = self.api('report?kind=plan&id=' + turn)['report']
            self.assertEqual(saved['tasks'][-1]['status'], 'local_answered')

    def test_unnamed_context_and_capability_routing(self):
        from aieos_orchestrator import named_context, recommend
        (self.root/'router.py').write_text('def route_request():\n    return "ollama"\n', encoding='utf-8')
        (self.root/'unrelated.py').write_text('def color():\n    return "blue"\n', encoding='utf-8')
        (self.root/'coding_jobs').mkdir()
        (self.root/'coding_jobs'/'router.py').write_text('private', encoding='utf-8')
        (self.root/'.env').write_text('PRIVATE=1', encoding='utf-8')
        names = named_context(self.root, 'Diagnostic du routage des demandes')
        self.assertIn('router.py', names)
        self.assertNotIn('unrelated.py', names)
        self.assertNotIn('.env', names)
        self.assertEqual(recommend({'prompt':'Analyse cette image','mode':'auto','files':[],
                                    'estimate':5}, {**self.discovery(), 'local': []},
                                   [('image.png','', 'image/png',b'')])['engine'], 'codex')
        self.assertEqual(recommend({'prompt':'Audit de l’architecture','mode':'auto',
                                    'files':['README.md','module.py'], 'source_bytes':30000,
                                    'estimate':5}, self.discovery())['engine'], 'codex')

    def test_direct_conversation_avoids_project_scan_and_models(self):
        from aieos_orchestrator import Orchestrator, intent_for, request_for
        prompts = [
            ('Bonjour', 'greeting'),
            ('Bonjour, que peux-tu faire pour moi ?', 'capabilities'),
            ('Salut, présente-moi tes capacités.', 'capabilities'),
            ("Bonjour, explique-moi brièvement ce que tu peux faire sur mon ordinateur et comment tu peux m'aider dans mes projets d'ingénierie IA.", 'capabilities'),
            ('Quelles sont tes capacités ?', 'capabilities'),
            ('What can you do?', 'capabilities'),
            ('What are your capabilities?', 'capabilities'),
        ]
        for prompt, operation in prompts:
            with self.subTest(prompt=prompt), patch('aieos_orchestrator.named_context', side_effect=AssertionError('unnecessary scan')):
                req = request_for(self.root, {'prompt':prompt}, self.discovery(), [])
                self.assertEqual(req['files'], [])
                self.assertEqual(req['route']['engine'], 'python')
                self.assertEqual(req['route']['operation'], operation)
                result = Orchestrator.deterministic(None, {'request':req}, {}, [], None)
                self.assertEqual(result['status'], 'completed')
                self.assertTrue(result['answer'])
        self.assertEqual(intent_for({'prompt':'Bonjour, corrige module.py'}, []), 'project')
        self.assertEqual(intent_for({'prompt':'Que peux-tu faire ? Puis modifie module.py'}, []), 'project')
        req = request_for(self.root, {'prompt':'Bonjour', 'files':['module.py']}, self.discovery(), [])
        self.assertEqual(req['route']['engine'], 'local')
        req = request_for(self.root, {'prompt':'Bonjour', 'mode':'local'}, self.discovery(), [])
        self.assertEqual(req['route']['engine'], 'local')

    def test_general_questions_and_preview_never_read_project_files(self):
        def forbidden(*args, **kwargs):
            self.fail('A general question opened the repository')
        with (self.running(), patch('aieos_orchestrator.named_context', side_effect=forbidden),
              patch('aieos_orchestrator.snapshot', side_effect=forbidden)):
            conv = self.conversation()
            cases = ('Explique-moi le machine learning.', 'Quelle est la différence entre RAG et fine-tuning ?',
                     'Comment organiser un projet Python ?', 'Compare apprentissage supervisé et non supervisé.',
                     'Explique les différences entre l’architecture RAG et le fine-tuning.',
                     'Explique les dépendances dans un projet Python.')
            for prompt in cases:
                with self.subTest(prompt=prompt):
                    calls = len(self.calls)
                    self.api('recommend', {'prompt':prompt,'project':'Démo'})
                    self.assertEqual(len(self.calls), calls)
                    turn = self.turn(conv, prompt)
                    row = self.wait_for(conv, 'completed')
                    self.assertEqual(row['id'],turn)
                    self.assertEqual(row['request']['files'],[])
                    self.assertEqual(row['result']['efficiency']['local_calls'],1)
                    self.assertEqual(len(self.calls), calls + 1)
                    self.assertFalse(any(e['kind'] == 'Lecture' for e in self.api('events?turn=' + turn)))
            self.assertFalse(self.cloud_calls)

    def test_scope_routes_search_file_edit_and_complex_codex(self):
        graph = self.root / 'aieos_graph.py'
        graph.write_text('def route_task():\n    return "local"\n', encoding='utf-8')
        (self.root/'test_graph.py').write_text('from aieos_graph import route_task\n', encoding='utf-8')
        with self.running():
            conv = self.conversation()
            self.turn(conv, 'Recherche les fonctions responsables du routage dans mon projet.')
            row = self.wait_for(conv,'completed')
            self.assertEqual(row['request']['route']['operation'],'symbols')
            self.assertIn('route_task',row['result']['answer'])
            self.assertEqual(row['result']['efficiency']['local_calls'],0)
            self.turn(conv, 'Explique le rôle de aieos_graph.py.')
            row = self.wait_for(conv, 'completed')
            self.assertEqual(row['request']['files'],[graph.name])
            self.turn(conv, 'Corrige un bug simple sur une copie protégée.')
            row = self.wait_for(conv, 'completed')
            self.assertEqual(row['request']['route']['operation'],'clarify_edit')
            from aieos_orchestrator import request_for
            req = request_for(self.root, {'prompt':'Peux-tu corriger aieos_graph.py sur une copie protégée ?'},
                              self.discovery(),[])
            self.assertEqual(req['route']['engine'],'local_edit')
            self.assertEqual(req['tests'],['test_graph.py'])
            self.turn(conv, 'Analyse une architecture complexe.')
            row = self.wait_for(conv,'completed')
            self.assertEqual(row['request']['route']['operation'],'clarify_project')
            codex = self.turn(conv, 'Analyse l’architecture complexe de ce projet en reprenant le résultat précédent.',
                              files=[graph.name], estimate=5)
            row = self.wait_for(conv,'approval_required')
            self.assertEqual(row['request']['route']['engine'],'codex')
            self.assertIn('Résultat précédent à vérifier',row['request']['prompt'])
            self.assertEqual(self.cloud_calls,[])
            self.api('authorize', {'id':codex,'approved':True})
            row = self.wait_for(conv,'completed')
            self.assertEqual(row['thread_id'],THREAD)

    def test_followup_intent_uses_one_bounded_probe_before_reading_scope(self):
        called = []
        class FollowupProvider(FakeProvider):
            def chat(self, messages, tools, **kwargs):
                if messages[0]['content'].startswith('Classify the message.'):
                    called.append(kwargs['predict'])
                    self_outer.assertNotIn('answer = 42', messages[-1]['content'])
                    return {'done':True,'done_reason':'stop','eval_count':1,'message':{'content':'{"intent":"project"}'}}
                return super().chat(messages, tools, **kwargs)
        self_outer = self
        with self.running():
            self.server.orchestrator.provider = lambda *a, **k: FollowupProvider(self.calls,self.gate,*a,**k)
            conv = self.conversation()
            self.turn(conv,'Explique module.py.')
            self.wait_for(conv,'completed')
            self.turn(conv,'Et le point d’entrée ?',estimate=5)
            row = self.wait_for(conv,'completed')
            self.assertEqual(row['request']['intent'],'project')
            self.assertEqual(row['request']['route']['engine'],'local')
            self.assertEqual(row['request']['files'],['module.py'])
            self.assertEqual(called,[32])
            self.assertEqual(row['result']['efficiency']['local_calls'],2)

    def test_auto_edit_keeps_inferred_tests_out_of_editable_files(self):
        from aieos_orchestrator import request_for
        (self.root/'test_module.py').write_text('from module import answer\n',encoding='utf-8')
        with patch('aieos_orchestrator.instruction_scope', return_value={}):
            request = request_for(self.root, {'prompt':'Corrige module', 'mode':'auto',
                                              'estimate':5}, self.discovery(), [])
        self.assertEqual(request['route']['engine'], 'coding')
        self.assertIn('module.py',request['files'])
        self.assertNotIn('test_module.py',request['files'])
        self.assertIn('test_module.py',request['tests'])

    def test_architecture_context_honors_git_ignore_and_cloud_prohibition(self):
        from aieos_orchestrator import named_context, request_for
        git_env = {k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
        subprocess.run(['git','-c','init.templateDir=','init','-q'], cwd=self.root, env=git_env, check=True)
        (self.root/'.gitignore').write_text('codex_*.json\nignored/\n', encoding='utf-8')
        for name in ('codex_probe_old.json', 'codex_run_old.json'):
            (self.root/name).write_text('{"architecture": "orchestrator graph planner"}', encoding='utf-8')
        subprocess.run(['git','add','-f','--','codex_run_old.json'], cwd=self.root, env=git_env, check=True)
        (self.root/'ignored').mkdir()
        (self.root/'ignored'/'architecture.py').write_text('import graph', encoding='utf-8')
        for name in ('aieos_orchestrator.py', 'aieos_graph.py', 'aieos_planner.py'):
            (self.root/name).write_text('import module\ndef build(): pass\n', encoding='utf-8')
        prompt = 'Analyse l’architecture AIEOS sans aucun appel cloud et sans modifier les fichiers.'
        names = named_context(self.root, prompt + ' Regarde codex_run_old.json.')
        self.assertTrue({'aieos_orchestrator.py','aieos_graph.py','aieos_planner.py'} <= set(names))
        self.assertFalse(any('codex_' in path or 'ignored/' in path for path in names))
        req = request_for(self.root, {'prompt':prompt,'estimate':5}, self.discovery(), [])
        self.assertEqual(req['route']['engine'],'python')
        req = request_for(self.root, {'prompt':prompt + ' Évalue les risques.','estimate':5}, self.discovery(), [])
        self.assertEqual(req['route']['engine'],'local')
        with self.assertRaisesRegex(ValueError, 'incompatible'):
            request_for(self.root, {'prompt':prompt,'estimate':5,'mode':'codex'}, self.discovery(), [])

    def test_incomplete_ollama_preserves_partial_and_retries_only_once(self):
        from aieos_orchestrator import IncompleteLocal, LocalContext
        events, budgets = [], []
        class Truncated:
            def chat(self, messages, tools, *, predict):
                budgets.append(predict)
                return {'done':True,'done_reason':'length','eval_count':predict,
                        'message':{'content':'Début utile','thinking':'privé'}}
        context = LocalContext(self.discovery()['local'][0], None, lambda *a, **k: Truncated(),
                               lambda *event: events.append(event), 4096)
        with self.assertRaisesRegex(IncompleteLocal, 'limite de génération') as error:
            context.call('Analyse', public=True)
        self.assertEqual(error.exception.partial, 'Début utile')
        self.assertEqual(len(budgets), 2)
        self.assertGreater(budgets[1], budgets[0])
        self.assertNotIn('privé', str(events))
        self.assertEqual([e[0] for e in events].count('Reprise locale'), 1)

    def test_adaptive_window_and_explicit_effort(self):
        from aieos_inference import window
        from aieos_orchestrator import LocalContext
        model = dict(self.discovery()['local'][0], size=3200 << 20, context=32768)
        available = dict(ram_available_mib=6000, vram_free_mib=1900, model_vram_mib=3200)
        self.assertEqual(window(model, None, 3606, available), 8192)
        self.assertEqual(window(model, None, 9000, available), 16384)
        self.assertEqual(window(model, None, 3606, {}), 4096)
        self.assertEqual(window(model, 4096, 3606, available), 4096)
        self.assertEqual(window(dict(model, context=4096), 8192, 1000, available), 4096)
        factory = lambda *args, **kw: FakeProvider(self.calls, self.gate, *args, **kw)
        local = LocalContext(model, None, factory, lambda *_:None, 8192)
        self.assertEqual(local.provider.effort, 'off')
        manual = LocalContext(model, 'on', factory, lambda *_:None, 8192)
        self.assertEqual(manual.provider.effort, 'on')
        self.assertGreater(manual.predict, local.predict)
        for phase in ('extraction', 'synthesis', 'final'):
            local.call('Analyse', phase=phase)
        caps = [m['num_predict'] for m in local.metrics]
        self.assertLess(caps[0], caps[1])
        self.assertLess(caps[1], caps[2])

    def test_real_read_results_facts_and_zero_duration(self):
        from aieos_evidence import inspect_sources, contradictions
        with patch.object(sys, 'path', [str(Path(__file__).parent / 'benchmarks'), *sys.path]):
            import pair_score
        path = Path(pair_score.__file__)
        sources = [(path.name, path.read_text(encoding='utf-8'), '')]
        facts = [f for f in inspect_sources(sources) if f['function'] == 'read_results']
        self.assertTrue(any(f.get('returns') == 'list' for f in facts))
        self.assertTrue(any(f.get('negative_guard') == 'seconds' for f in facts))
        self.assertEqual(contradictions('read_results() retourne une liste. La durée peut être zéro.', sources, facts), [])
        data = pair_score.manifest()['result_template']
        for row in data['rows'].values():
            row.update(seconds=0, passed=True)
        fixture = self.root / 'sample.json'
        fixture.write_text(json.dumps(data))
        self.assertIsInstance(pair_score.read_results(fixture), list)
        next(iter(data['rows'].values()))['seconds'] = -1
        fixture.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            pair_score.read_results(fixture)

    def test_reasoning_without_visible_progress_does_not_repeat(self):
        from aieos_orchestrator import IncompleteLocal, LocalContext
        class Empty:
            def chat(self, *args, **options):
                return {'done':True,'done_reason':'length','message':{'thinking':'hidden','content':''}}
        context = LocalContext(self.discovery()['local'][0], 'on', lambda *a, **k:Empty(), lambda *_:None, 8192)
        with self.assertRaises(IncompleteLocal):
            context.call('Analyse')
        self.assertEqual(len(context.metrics), 1)
        self.assertTrue(context.metrics[0]['reasoning_observed'])
        self.assertNotIn('hidden', str(context.metrics))

    def test_missing_source_and_contradictions_are_not_successes(self):
        with self.running():
            conv = self.conversation()
            self.turn(conv, 'Explique le rôle de unavailable.py.')
            self.assertIn('source accessible', self.wait_for(conv, 'needs_review')['result']['reason'])
            self.assertEqual(self.calls, [])
            class Wrong:
                def chat(self, *args, **options):
                    return {'done':True,'done_reason':'stop','message':{'content':
                            'group_items() retourne un dictionnaire. La durée doit être strictement positive.'}}
            self.server.orchestrator.provider = lambda *a, **k: Wrong()
            (self.root/'module.py').write_text(
                'def group_items(seconds):\n    if seconds < 0:\n        raise ValueError()\n    return [seconds]\n')
            self.turn(conv, 'Analyse ce fichier sans appel cloud.', files=['module.py'])
            result = self.wait_for(conv, 'needs_review')['result']
            self.assertEqual(len(result['quality']['conflicts']), 2)
            self.assertIn('type list', result['answer'])
            self.assertIn('seconds < 0', result['answer'])
            self.assertFalse(result['escalation_available'])
            self.assertEqual(self.cloud_calls, [])

    def test_feedback_is_explicit_and_relabels_without_exporting_data(self):
        from benchmarks.feedback import collect, export
        destination = self.root / 'feedback.sqlite3'
        with self.running():
            ident = self.turn(self.conversation(), 'Explique le projet Tilleul.', mode='local',
                              files=['module.py'])
            self.wait_for(self.server.sessions.turn(ident)['conversation'], 'completed')
            self.assertFalse(destination.exists())
            collect(self.db, destination, ident, 'failed')
            collect(self.db, destination, ident, 'corrected')
            rows = list(export(destination))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['outcome'], 'corrected')
            self.assertNotIn(ident, str(rows))
            self.assertNotIn('Tilleul', str(rows))
            self.assertNotIn('module.py', str(rows))

    def test_architecture_and_literal_search_use_observed_python_results(self):
        (self.root/'orchestrator.py').write_text('import planner\ndef run(): pass\n', encoding='utf-8')
        (self.root/'planner.py').write_text('def plan(): pass\n', encoding='utf-8')
        with self.running():
            conv = self.conversation()
            self.turn(conv, 'Analyse l’architecture et les imports sans appel cloud.')
            architecture = self.wait_for(conv, 'completed')['result']
            self.assertTrue(architecture['quality']['structure_verified'])
            self.assertIn('`planner.py` (L1)',architecture['answer'])
            self.turn(conv, 'Cherche "import planner"', files=['orchestrator.py'])
            search = self.wait_for(conv, 'completed')['result']
            self.assertEqual(search['quality']['matches'], 1)
            self.assertIn('orchestrator.py:L1', search['answer'])
            self.assertFalse(self.calls)
            self.assertFalse(self.cloud_calls)

    def test_functional_architecture_uses_one_evidence_selection_and_fails_closed(self):
        (self.root/'orchestrator.py').write_text(
            'def local(execute):\n    graph = build_graph(local_runner=execute)\n'
            '    state = graph.invoke({"local_requested": True})\n    return state.get("local_result")\n'
            + '# Large irrelevant block\n' * 1200, encoding='utf-8')
        (self.root/'graph.py').write_text(
            'def other_node(state, local_runner):\n    return local_update(state, local_runner)\n'
            'def local_update(state, runner):\n    result = runner(state)\n    return {"local_result": result}\n', encoding='utf-8')
        (self.root/'helper.py').write_text('def helper():\n    return setup()\n', encoding='utf-8')
        invalid = '{"details":[],"answer":"invented.py"}'
        responses = iter(['{"details":[]}', invalid, invalid])
        calls = []

        class Selector:
            def chat(self, messages, tools, *, predict):
                calls.append((messages, predict))
                return {'done':True, 'done_reason':'stop', 'message':{'content':next(responses)}}

        with self.running():
            self.server.orchestrator.provider = lambda *a, **k: Selector()
            conv = self.conversation()
            prompt = ('Explique la collaboration entre orchestrator.py et graph.py. '
                      'Reste en lecture seule, sans appel cloud.')
            self.turn(conv, prompt)
            result = self.wait_for(conv, 'completed')['result']
            self.assertTrue(result['quality']['architecture_evidence_only'])
            self.assertIn('`orchestrator.py:3`', result['answer'])
            self.assertIn('`graph.py:5`', result['answer'])
            self.assertIn('`local_requested=True`', result['answer'])
            self.assertEqual([m['phase'] for m in result['metrics']], ['evidence'])
            self.assertEqual(calls[0][1], 192)
            self.assertNotIn('Large irrelevant block', str(calls[0][0]))
            self.turn(conv, prompt)
            verified = self.wait_for(conv, 'completed')['result']
            self.assertFalse(verified['quality']['architecture_selection_valid'])
            self.assertEqual(verified['answer'], result['answer'])
            self.turn(conv, prompt.replace('et graph.py', 'et graph.py et helper.py'))
            rejected = self.wait_for(conv, 'needs_review')['result']
            self.assertIsNone(rejected.get('answer'))
            self.assertIn('`local_result`', rejected['local_evidence']['Architecture'])
            self.assertNotIn('invented.py', str(rejected))
            self.assertFalse(rejected['escalation_available'])
            self.assertEqual(len(calls), 3)
            self.assertFalse(self.cloud_calls)

    def test_truncation_recovery_is_bounded_per_call_and_per_turn(self):
        from aieos_orchestrator import IncompleteLocal, LocalContext, MAX_LOCAL_PROMPT_TOKENS
        budgets = []

        class Truncated:
            def chat(self, messages, tools, *, predict):
                budgets.append(predict)
                return {'done':True, 'done_reason':'length', 'message':{'content':'début'}}

        context = LocalContext(self.discovery()['local'][0], 'off', lambda *a, **kw: Truncated(), lambda *a: None, 8192)
        for phase in ('evidence', 'extraction', 'extraction'):
            with self.assertRaises(IncompleteLocal):
                context.call('Analyse', phase=phase)
        self.assertEqual(budgets, [192, 384, 448, 896, 448])
        context.input_estimate = MAX_LOCAL_PROMPT_TOKENS
        with self.assertRaisesRegex(IncompleteLocal, 'Budget cumulé'):
            context.call('Encore une analyse', phase='evidence')
        self.assertEqual(len(budgets), 5)

    def test_architecture_keeps_verified_structure_if_ollama_cites_unknown_file(self):
        (self.root/'orchestrator.py').write_text('import planner\ndef run(): pass\n', encoding='utf-8')
        (self.root/'planner.py').write_text('def plan(): pass\n', encoding='utf-8')
        class BadCitation:
            def chat(self, messages, tools, *, predict):
                return {'done':True,'done_reason':'stop','eval_count':12,
                        'message':{'content':'Le système passe par invented.py.'}}
        with self.running():
            self.server.orchestrator.provider = lambda *a, **k: BadCitation()
            conv = self.conversation()
            self.turn(conv, 'Évalue les risques de cette architecture sans aucun appel cloud.', estimate=5)
            result = self.wait_for(conv, 'needs_review')['result']
            self.assertTrue(result['quality']['structure_verified'])
            self.assertIn('`planner.py` (L1)',result['answer'])
            self.assertNotIn('invented.py',result['answer'])
            self.assertFalse(result['escalation_available'])
            self.assertFalse(self.cloud_calls)

    def test_retry_rejects_changed_sources_and_reuses_fragments(self):
        original = 'Résumé des faits pertinents'
        path = self.root/'module.py'
        path.write_text('answer = 42\n' * 400, encoding='utf-8')
        with self.running():
            server = self.server.orchestrator
            generated = []
            class Partial:
                def chat(self, messages, tools, *, predict):
                    value = messages[-1]['content']
                    generated.append(value)
                    failed = 'Documents de référence' not in value and 'Notes des sources' in value
                    return {'done':True,'done_reason':'length' if failed else 'stop',
                            'eval_count':12,'message':{'content':'Résultat partiel utile'}}
            server.provider = lambda *a, **k: Partial()
            conv = self.conversation()
            turn = self.turn(conv, original, files=['module.py'])
            self.wait_for(conv, 'needs_review')
            self.assertTrue(any('Objectif d’analyse' in value for value in generated))
            generated.clear()
            resumed = self.turn(conv, '', retry_from=turn)
            row = self.wait_for(conv, 'needs_review')
            self.assertEqual(row['id'], resumed)
            self.assertGreater(row['result']['efficiency']['cache_hits'], 0)
            self.assertFalse(any('Objectif d’analyse' in value for value in generated))
            path.write_text('answer = 0\n',encoding='utf-8')
            with self.assertRaises(HTTPError):
                self.turn(conv,'',retry_from=resumed)
            self.assertEqual(self.cloud_calls, [])

    def test_plan_python_codex_local_handoff_requires_approval(self):
        def plan(*_args, **_kwargs):
            return {'tasks': [
                {'id':'T1','engine':'python','goal':'Lis la première ligne de README.md',
                 'acceptance':'Première ligne exacte','files':['README.md'],'depends_on':[]},
                {'id':'T2','engine':'codex','goal':'Analyse le module',
                 'acceptance':'Constat vérifiable','files':['module.py'],'depends_on':['T1']},
                {'id':'T3','engine':'local','goal':'Croiser les résultats',
                 'acceptance':'Synthèse','files':['README.md'],'depends_on':['T2']},
            ]}, {'input_tokens':25,'output_tokens':10}
        with self.running():
            self.server.orchestrator.planner = plan
            conv = self.conversation()
            original = self.turn(conv, 'Audit de l’architecture et des modules',
                                 files=['README.md','module.py'])
            row = self.wait_for(conv, 'needs_review')
            self.assertEqual(row['result']['tasks'][0]['analysis']['answer'], 'Projet Tilleul')
            self.assertEqual(row['result']['tasks'][1]['status'], 'approval_required')
            self.assertEqual(row['result']['efficiency']['python_calls_avoided'], 1)
            self.assertEqual(self.cloud_calls, [])
            delegated = self.turn(conv, 'Autorise T2 du plan', estimate=5)
            waiting = self.wait_for(conv, 'approval_required')
            self.assertEqual(waiting['id'], delegated)
            self.assertEqual(waiting['request']['delegation'], {'plan_id':original, 'task_id':'T2'})
            self.assertIn('Projet Tilleul', waiting['request']['prompt'])
            self.assertEqual(self.cloud_calls, [])
            self.api('authorize', {'id':delegated,'approved':True})
            final = self.wait_for(conv, 'completed')
            self.assertEqual(final['result']['plan_status'], 'completed')
            self.assertEqual(final['result']['tasks'][-1]['status'], 'local_answered')
            self.assertTrue(any('Réponse Codex simulée.' in call['content'] for call in self.calls))
            self.assertEqual(final['thread_id'], THREAD)
            report = self.api('report?kind=plan&id=' + original)['report']
            self.assertEqual(report['status'], 'completed')
            self.assertEqual(report['tasks'][1]['analysis']['usage'], {'input_tokens':50})
            self.assertTrue(any(x.get('input_tokens') == 50 for x in
                                final['result']['efficiency']['observed_usage']))

    def test_plan_delegation_rejects_changed_sources_before_cloud(self):
        def plan(*_args, **_kwargs):
            return {'tasks': [{'id':'T1','engine':'codex','goal':'Analyse le module',
                               'acceptance':'Constat précis','files':['module.py'],
                               'depends_on':[]}]}, {'input_tokens':12}
        with self.running():
            self.server.orchestrator.planner = plan
            conv = self.conversation()
            self.turn(conv, 'Audit de l’architecture et des modules',
                      files=['README.md','module.py'])
            self.wait_for(conv, 'needs_review')
            (self.root/'module.py').write_text('answer = 99\n',encoding='utf-8')
            with self.assertRaises(HTTPError):
                self.turn(conv, 'Autorise T1 du plan', estimate=5)
            self.assertEqual(self.cloud_calls, [])

    def test_cloud_approval_quota_restart_and_resume(self):
        self.quota_remaining = 20
        with self.running():
            conv = self.conversation()
            turn = self.turn(conv, 'Analyse ce document', mode='codex', files=['README.md'], estimate=5, reserve=20)
            self.wait_for(conv, 'approval_required')
            self.assertFalse(self.cloud_calls)
            self.api('authorize', {'id':turn,'approved':True})
            row = self.wait_for(conv, 'waiting_quota')
            self.assertFalse(row['result']['cloud_execution_attempted'])
            self.assertEqual(row['result']['quota']['reserve_percent'], 20)
        with self.running():
            self.assertEqual(self.wait_for(conv, 'waiting_quota')['id'], turn)
            self.assertEqual(len(self.cloud_calls), 1)
            self.quota_remaining = 80
            self.api('authorize', {'id':turn,'approved':True})
            row = self.wait_for(conv, 'completed')
            self.assertEqual(row['thread_id'], THREAD)
            self.assertEqual(self.cloud_calls[-1][1].parent, self.root / 'mission_receipts')
            self.assertEqual(row['result']['usage'], {'input_tokens':50})
            self.assertTrue(any(event['kind'] == 'Session Codex' for event in self.api('events?turn=' + turn)))
            continuation = self.turn(conv, 'Poursuis l’analyse', mode='codex', estimate=3, resume_from=turn)
            self.wait_for(conv, 'approval_required')
            self.api('authorize', {'id':continuation,'approved':True})
            self.wait_for(conv, 'completed')
            self.assertEqual(self.cloud_calls[-1][-1]['resume'], THREAD)
            self.assertEqual(self.cloud_calls[-1][1], self.cloud_calls[-2][1])

    def test_cloud_rejects_changes_and_secrets(self):
        with self.running():
            conv = self.conversation()
            turn = self.turn(conv, 'Analyse ce fichier', mode='codex', files=['README.md'], estimate=5)
            (self.root/'README.md').write_text('Modifié', encoding='utf-8')
            self.api('authorize', {'id':turn,'approved':True})
            self.assertIn('ont changé', self.wait_for(conv, 'needs_review')['result']['reason'])
            with self.assertRaises(HTTPError):
                self.turn(conv, 'api_key="sk-proj-' + 'x' * 30 + '"', mode='codex', estimate=5)
            self.assertFalse(self.cloud_calls)

    def test_changed_global_instructions_require_a_new_approval(self):
        with self.running():
            conv = self.conversation()
            self.instruction_scope['AGENTS.md'] = 'original'
            turn = self.turn(conv, 'Fais une analyse', mode='codex', estimate=5)
            row = self.wait_for(conv, 'approval_required')
            self.assertEqual(row['request']['codex_instructions'], {'AGENTS.md':'original'})
            self.instruction_scope['AGENTS.md'] = 'changed'
            self.api('authorize', {'id':turn,'approved':True})
            self.assertIn('instructions globales Codex ont changé', self.wait_for(conv, 'needs_review')['result']['reason'])
            self.assertEqual(self.cloud_calls, [])

    def test_interrupted_cloud_work_is_not_replayed(self):
        store = Conversations(self.db)
        conv = store.create('Démo', self.root)
        ident = uuid.uuid4().hex
        req = dict(prompt='Analyse', route=dict(engine='codex', reason='Test'), tokens=3)
        store.submit(conv, ident, req, [])
        store.authorize(ident)
        self.assertEqual(store.claim()['id'], ident)
        store.event(ident, 'Réponse partielle', 'Codex', {'item':'partial', 'delta':'Texte reçu'})
        with self.running():
            row = self.wait_for(conv, 'interrupted')
            self.assertEqual(row['id'], ident)
            self.assertEqual(row['result']['partial_answer'], 'Texte reçu')
            self.assertEqual(self.cloud_calls, [])

    def test_coding_turn_runs_independent_tests_and_preserves_original(self):
        import aieos_coding
        original = self.root / 'module.py'
        (self.root/'test_module.py').write_text(
            'import unittest\nfrom module import answer\n\nclass Suite(unittest.TestCase):\n'
            '    def test_answer(self):\n        self.assertEqual(answer, 43)\n',encoding='utf-8')

        def simulate_cli(args, **options):
            if 'login' in args:
                return subprocess.CompletedProcess(args,0,'Logged in using ChatGPT','')
            if 'sandbox' in args:
                child = args[args.index('--') + 1:]
                if '-c' in child:
                    return subprocess.CompletedProcess(args,0,'AIEOS_SCOPE_OK','')
                return subprocess.run(child, **options)
            stage = Path(options['cwd'])
            (stage/'module.py').write_text('answer = 43\n',encoding='utf-8')
            events = [{'type':'thread.started','thread_id':THREAD},
                      {'type':'item.completed','item':{'type':'agent_message','text':'Constante corrigée.'}},
                      {'type':'turn.completed','usage':{'input_tokens':9}}]
            return subprocess.CompletedProcess(args,0,'\n'.join(map(json.dumps, events)),'')

        def coding(*args,**options):
            return aieos_coding.run(*args,**options,runner=simulate_cli,finder=lambda _: 'fake',
                                    mode_reader=lambda: 'elevated')

        with self.running(), patch.dict('os.environ',{'OPENAI_API_KEY':'','CODEX_API_KEY':''}), \
             patch('aieos_codex_session.mcp_inventory',return_value={}):
            self.server.orchestrator.coding = coding
            conv = self.conversation()
            turn = self.turn(conv, 'Corrige la constante', files=['module.py'], tests=['test_module.py'], estimate=5)
            self.wait_for(conv, 'approval_required')
            self.api('authorize', {'id':turn,'approved':True})
            result = self.wait_for(conv, 'completed')['result']
            self.assertEqual(result['executor_status'], 'candidate_tests_passed')
            self.assertEqual(original.read_text(encoding='utf-8'), 'answer = 42\n')
            self.assertTrue(result['diff_available'])
            self.assertIn('+answer = 43', self.api('diff?id=' + result['receipt']['id'])['diff'])
            self.assertIn('Tests indépendants', [e['kind'] for e in self.api('events?turn=' + turn)])


class DocumentTest(unittest.TestCase):
    def test_qwen_analysis_markup_stays_out_of_the_answer(self):
        from aieos_local_agent import assistant_text
        self.assertEqual(assistant_text('qwen3:4b',{'content':'Note du modèle\n</think>\n\nRéponse'}), 'Réponse')
        self.assertEqual(assistant_text('nemotron-3-nano:4b',{'content':'<think>Note</think>Réponse'}), 'Réponse')
        example = '```xml\n<think>example\n</think>\n```'
        self.assertEqual(assistant_text('qwen3:4b', {'content':example}),example)

    def test_zip_does_not_extract_and_rejects_traversal(self):
        raw = archive([('folder/report.txt','rapport'),('sample.bin','données')])
        result = extract('source.zip', raw)
        self.assertIn('rapport', result)
        self.assertIn('contenu non analysé', result)
        for name in ('../outside.txt','C:/other.txt','/absolute.txt','report.txt:stream'):
            with self.subTest(name=name), zipfile.ZipFile(io.BytesIO(archive([(name,'x')]))) as z:
                with self.assertRaises(ValueError):
                    archive_members(z)
        data = archive([('a/b.txt','x')]).replace(b'a/b.txt', b'a\\b.txt')
        with zipfile.ZipFile(io.BytesIO(data)) as z, self.assertRaises(ValueError):
            archive_members(z)

    def test_spreadsheet_and_word_read_real_xml(self):
        workbook = archive([
            ('xl/workbook.xml', '<workbook xmlns:r="urn:r"><sheets><sheet name="Valeurs" r:id="r1"/></sheets></workbook>'),
            ('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="r1" Type="urn:/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'),
            ('xl/worksheets/sheet1.xml','<worksheet><row><c r="A1" t="inlineStr"><is><t>Produit</t></is></c>'
             '<c r="B1"><f>21*2</f><v>42</v></c></row></worksheet>'),
        ])
        self.assertIn('A1=Produit\tB1=42 [formule 21*2]', extract('test.xlsx', workbook))
        document = archive([('word/document.xml', '<document><body><p><r><t>Un document</t></r></p></body></document>')])
        self.assertEqual(extract('test.docx', document), 'Un document')

    def test_codex_stdout_is_forwarded_while_process_is_running(self):
        observations = []
        payload = 'original ' * 5000
        program = ("import sys,time; data=sys.stdin.read(); print(len(data),flush=True); "
                   "time.sleep(.8); print('end',flush=True)")
        with tempfile.TemporaryDirectory() as folder:
            start = time.monotonic()
            process = stream_turn([sys.executable, '-c', program, '-'], payload, folder, 6, subprocess.run,
                                  lambda kind, line: observations.append((kind, line.strip(), time.monotonic() - start)))
        self.assertEqual(process.returncode, 0)
        self.assertEqual([entry[:2] for entry in observations],
                         [('codex_line', str(len(payload))), ('codex_line', 'end')])
        self.assertGreater(observations[1][2] - observations[0][2], .55)

    def test_app_server_passes_no_environment_and_uses_actual_token_counts(self):
        sent, events = [], []
        config = dict(mcp_servers={}, web_search='disabled',
                      features={k:False for k in (*DISABLED_FEATURES,'shell_tool')})
        with tempfile.TemporaryDirectory() as folder:
            root = str(Path(folder).resolve())
            notifications = iter([
                {'method':'item/agentMessage/delta','params':{'threadId':THREAD,'turnId':'other','itemId':'j','delta':'Autre tour'}},
                {'method':'item/reasoning/textDelta','params':{'threadId':THREAD,'turnId':'x','delta':'Interne'}},
                {'method':'item/agentMessage/delta','params':{'threadId':THREAD,'turnId':'x','itemId':'j','delta':'O'}},
                {'method':'item/completed','params':{'threadId':THREAD,'turnId':'x',
                                                    'item':{'type':'agentMessage','id':'j','text':'OK'}}},
                {'method':'thread/tokenUsage/updated','params':{'threadId':THREAD,'tokenUsage':{'last':{'inputTokens':7}}}},
                {'method':'turn/completed','params':{'threadId':THREAD,'turn':{'id':'x','status':'completed'}}},
            ])

            def response(ident, notify=None):
                if ident == 1:
                    return {'config':config}
                if ident == 2:
                    return dict(cwd=root, thread={'id':THREAD}, sandbox={'type':'readOnly'},
                                approvalPolicy='never', modelProvider='openai',instructionSources=[])
                return {'turn':{'id':'x','status':'inProgress'}}

            @contextmanager
            def simulated(*args, **options):
                yield sent.append, response, lambda: next(notifications)

            with (
                patch('aieos_codex_session.supports_no_environment',return_value=True),
                patch('aieos_codex_session.app_server',simulated),
                patch('aieos_codex_session.instruction_scope',return_value={}),
                patch('aieos_codex_session.mcp_inventory',return_value={}),
            ):
                result = text_session(sys.executable,root,'Données approuvées','demo','low',[],None,
                                      lambda *parts: events.append(parts))
                self.assertEqual([r['method'] for r in sent], ['config/read','thread/start','turn/start'])
                self.assertEqual(sent[-1]['params']['environments'], [])
                self.assertEqual(sent[-1]['params']['input'][0]['text'], 'Données approuvées')
                self.assertEqual(result['usage']['input_tokens'], 7)
                self.assertEqual(result['answer'], 'OK')
                public = [json.loads(data) for kind, data in events if kind == 'codex_line']
                self.assertIn({'type':'item.agent_message.delta','item_id':'j','delta':'O'}, public)
                self.assertNotIn('Autre tour', str(public))
                self.assertNotIn('Interne', str(public))
                sent.clear()
                notifications = iter([
                    {'id':4, 'result':{}},
                    {'method':'item/agentMessage/delta', 'params':{'threadId':THREAD,'turnId':'x',
                                                                 'itemId':'p','delta':'Partiel'}},
                    {'method':'turn/completed', 'params':{'threadId':THREAD,'turn':{'id':'x','status':'interrupted'}}},
                ])
                events.clear()
                stopped = text_session(sys.executable,root,'Analyse','demo','low',[],None,
                                       lambda *parts: events.append(parts),
                                       interrupt=lambda stop: stop() if stop else None)
                self.assertEqual(sent[-1]['method'], 'turn/interrupt')
                self.assertEqual(sent[-1]['params'], {'threadId':THREAD,'turnId':'x'})
                self.assertEqual(stopped['status'], 'interrupted')
                self.assertIn('Partiel', str(events))
                sent.clear()
                notifications = iter([
                    {'id':4, 'error':{'code':-32602}},
                    {'method':'item/completed', 'params':{'threadId':THREAD,'turnId':'x',
                                                         'item':{'type':'agentMessage','id':'p','text':'Suite'}}},
                    {'method':'turn/completed', 'params':{'threadId':THREAD,'turn':{'id':'x','status':'completed'}}},
                ])
                events.clear()
                refused_stop = text_session(sys.executable,root,'Analyse','demo','low',[],None,
                                            lambda *parts: events.append(parts),
                                            interrupt=lambda stop: stop() if stop else None)
                self.assertEqual(refused_stop['status'], 'completed_unverified')
                self.assertIn('Arrêt refusé', [kind for kind, _ in events])
                sent.clear()
                config['mcp_servers'] = {'unexpected': {'enabled':True}}
                refusal = text_session(sys.executable,root,'Données approuvées','demo','low',[],None,
                                       lambda *parts: None)
                self.assertFalse(refusal['cloud_execution_attempted'])
                self.assertEqual([r['method'] for r in sent], ['config/read'])


if __name__ == '__main__':
    unittest.main()

"""Offline simulations for the web model selector and receipt timeline."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import aieos_codex
import aieos_coding
from aieos_codex_binary import npm_candidates
import aieos_mission
import aieos_models as models
import aieos_web
from aieos_graph import example
from aieos_timeline import timeline
from codex_quota import read_models


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.catalog = {
            'local': [dict(model='demo:4b', tools=True, efforts=['off','on'], size=10)],
            'codex': [dict(model='demo-cloud', default=True, efforts=['low','high'], preferred='low')]}
        self.body = dict(project='AIEOS', prompt='Audit du code', files=['README.md'], estimate=5)

    def test_pagination(self):
        server = """import sys,json
for line in sys.stdin:
    m=json.loads(line)
    if m['method']=='initialized': continue
    if m['method']=='initialize': result={}
    else:
        assert m['method']=='model/list'
        page=m['params'].get('cursor')
        result={'data':[{'model':page or 'one'}], 'nextCursor':None if page else 'two'}
    print(json.dumps({'id':m['id'],'result':result}),flush=True)
"""
        self.assertEqual(read_models([sys.executable,'-B','-c',server]), [{'model':'one'},{'model':'two'}])

    def test_discovery(self):
        with patch.object(models,'ollama',side_effect=[
                {'models':[{'name':'demo:4b'},{'name':'remote'}]},
                {'capabilities':['tools','thinking']},{'remote_host':'remote'}]), \
             patch.object(models,'read_models',return_value=[
                {'id':'hidden','hidden':True},
                {'model':'demo-cloud','supportedReasoningEfforts':[{'reasoningEffort':'high'}]}]):
            catalog = models.discover()
        self.assertEqual([m['model'] for m in catalog['local']], ['demo:4b'])
        self.assertEqual(catalog['local'][0]['efforts'], ['off','on'])
        self.assertEqual([m['efforts'] for m in catalog['codex']], [['high']])

    def test_windows_npm_discovery_requires_matching_native_package(self):
        with tempfile.TemporaryDirectory() as folder:
            prefix = Path(folder)
            launcher = prefix / 'node_modules' / '@openai' / 'codex'
            native = launcher / 'node_modules' / '@openai' / 'codex-win32-x64'
            native.mkdir(parents=True)
            manifest = native / 'package.json'
            (launcher / 'package.json').write_text(json.dumps({'name':'@openai/codex','version':'0.166.0'}))
            binary = native / 'vendor' / 'x86_64-pc-windows-msvc' / 'bin' / 'codex.exe'
            manifest.write_text(json.dumps({'name':'@openai/codex','version':'0.166.0-win32-x64'}))
            self.assertIn((binary, '0.166.0'), list(npm_candidates(prefix, 'x64')))
            manifest.write_text(json.dumps({'name':'@openai/codex','version':'0.165.0-win32-x64'}))
            self.assertNotIn((binary, '0.166.0'), list(npm_candidates(prefix, 'x64')))

    def test_discover_dynamic_ollama_model_excludes_remote_tags(self):
        tags = {'models':[{'name':'qwen3.5:4b','size':3324173934}, {'name':'x:latest-cloud'},
                           {'name':'alias','remote_model':'x'}, {'name':'x:cloud'}]}
        capabilities = {'capabilities':['completion','tools','thinking','vision'],
                        'model_info':{'qwen.context_length':262144}}
        with patch.object(models,'ollama',side_effect=[tags,capabilities]) as provider:
            catalog = models.discover(codex=False)
        self.assertEqual(provider.call_count, 2)
        self.assertEqual([x['model'] for x in catalog['local']], ['qwen3.5:4b'])
        item = catalog['local'][0]
        self.assertTrue(item['vision'] and item['tools'] and item['reasoning'])
        self.assertEqual(item['context'], 262144)

    def test_embedding_model_cannot_route_conversation_or_vision(self):
        from aieos_orchestrator import find_model
        name = 'qwen3-embedding:0.6b'
        with patch.object(models, 'ollama', side_effect=[
                {'models':[{'name':name}]}, {'capabilities':['embedding','tools','vision']}]):
            catalog = models.discover(codex=False)
        model = catalog['local'][0]
        self.assertTrue(model['embedding'])
        self.assertFalse(model['completion'] or model['vision'] or model['tools'])
        for vision in (False, True):
            self.assertIsNone(find_model(catalog, 'local', None, vision=vision))
            with self.assertRaises(ValueError):
                find_model(catalog, 'local', name, vision=vision)
        with self.assertRaises(ValueError):
            models.options('local', name, '', catalog)

    def test_quota_and_approval(self):
        with patch.object(models,'read_quota',side_effect=[example(80),example(11),RuntimeError()]):
            choice = models.recommend(self.body,self.catalog)
            self.assertEqual((choice['mode'],choice['effort']), ('codex','high'))
            with self.assertRaises(ValueError):
                aieos_web.command(dict(self.body,**choice),self.catalog)
            for _ in range(2):
                self.assertEqual(models.recommend(self.body,self.catalog)['mode'],'local')

    def test_web_options(self):
        body = dict(self.body, mode='local',model='demo:4b',effort='off')
        args = aieos_web.command(body,self.catalog)
        self.assertEqual(args[-6:],['--engine','local','--model','demo:4b','--effort','off'])
        for bad in [dict(effort='high'),dict(model='unknown')]:
            with self.assertRaises(ValueError):
                aieos_web.command({**body,**bad},self.catalog)

    def test_local_checkpoint(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(models,'ollama',return_value={'capabilities':['tools','thinking']}), \
             patch('aieos_local_agent.request',return_value={'done':True,'message':{'content':'ok'}}) as chat:
            root = Path(tmp)
            report,_ = aieos_mission.run('P',root,[],'Bonjour',engine='local',selected_model='demo:4b',
                effort='on',reports=root/'reports',db=root/'test.sqlite3')
            self.assertEqual(report['status'],'local_answered',report)
            self.assertTrue((root/'test.sqlite3').exists())
            payload = chat.call_args.args[1]
            self.assertEqual(payload['model'],'demo:4b')
            self.assertIs(payload['think'],True)

    def test_codex_executors(self):
        calls = []
        def fake(args, **kwargs):
            if 'login' in args:
                return subprocess.CompletedProcess(args,0,'Logged in using ChatGPT','')
            if 'cmd.exe' in args:
                return subprocess.CompletedProcess(args,0,'ABC','')
            if 'sandbox' in args:
                return subprocess.CompletedProcess(args,0,'ABC','Ran 1 test in 0.01s\n\nOK\n')
            calls.append(args)
            return subprocess.CompletedProcess(args,0,'{"type":"turn.completed"}\n','')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{},clear=True), \
             patch.object(aieos_codex,'native_mode',return_value='unelevated'), \
             patch('aieos_codex_session.mcp_inventory',return_value={}), \
             patch.object(aieos_coding,'ROOT',Path(tmp)):
            root = Path(tmp)
            (root/'main.py').write_text('ABC\n')
            (root/'test_main.py').write_text('import unittest\n')
            opts = dict(runner=fake,finder=lambda _: 'fake',model='demo-cloud',effort='high')
            aieos_codex.run_mission('P',root,'main.py','Read',5,True,reader=lambda:example(80),**opts)
            aieos_coding.run('P',root,['main.py'],['test_main.py'],[],'Edit',5,True,
                admit=lambda _: {'status':'candidate_only'},mode_reader=lambda:'unelevated',**opts)
        self.assertEqual(len(calls),2)
        for args, sandbox in zip(calls,['read-only','workspace-write']):
            self.assertEqual(args[args.index('--sandbox')+1],sandbox)
            self.assertEqual(args[args.index('--model')+1],'demo-cloud')
            self.assertIn('model_reasoning_effort="high"',args)

    def test_mcp_isolation_rebuilds_transports_without_credentials(self):
        from aieos_codex_session import disabled_mcp_flags
        entries = {'demo-http':{'enabled':True,'url':'https://example.invalid/TEXT_TO_KEEP_PRIVATE'},
                   'demo-stdio':{'enabled':True,'command':'TEXT_TO_KEEP_PRIVATE',
                                 'env':{'KEY':'TEXT_TO_KEEP_PRIVATE'}}}
        calls, requests = [], []

        @contextmanager
        def config_only(args, timeout, **options):
            calls.append(args)
            state = entries if len(calls) == 1 else {name:{**entry,'enabled':False} for name,entry in entries.items()}
            yield requests.append, lambda _: {'config':{'mcp_servers':state}}, None

        with patch('aieos_codex_session.app_server',side_effect=config_only):
            flags = disabled_mcp_flags('codex','.')
        self.assertIn('enabled=false,url=',flags[1])
        self.assertIn('enabled=false,command=',flags[1])
        self.assertNotIn('TEXT_TO_KEEP_PRIVATE',str(calls))
        self.assertEqual(calls[1][-3:], [*flags,'app-server'])
        self.assertEqual([r['method'] for r in requests],['config/read','config/read'])

        active = {name:(True,kind) for name,kind in (('demo-stdio','stdio'),('demo-http','streamable_http'))}
        with patch('aieos_codex_session.mcp_inventory',return_value=active):
            with self.assertRaisesRegex(ValueError,'désactivation'):
                disabled_mcp_flags('codex','.')

    def test_mcp_inventory_masks_native_configuration_errors(self):
        from aieos_codex_session import disabled_mcp_flags, metadata_guard
        from codex_quota import QuotaProbeError
        with patch('aieos_codex_session.app_server',side_effect=QuotaProbeError('invalid transport TEXT_TO_KEEP_PRIVATE')):
            with self.assertRaises(ValueError) as error:
                disabled_mcp_flags('codex','.')
        self.assertNotIn('TEXT_TO_KEEP_PRIVATE',str(error.exception))
        for servers in ({'unexpected':{'enabled':True}}, {'unexpected':{}}, ['malformed']):
            with self.assertRaisesRegex(ValueError,'MCP'):
                metadata_guard({'config':{'mcp_servers':servers}})

    def test_observed_only(self):
        raw = json.dumps({'type':'item.completed','item':{'type':'command_execution',
            'command':'cat actual.py','exit_code':0,'aggregated_output':'private'}})
        rows = timeline({'files':['allowed.py'],'codex':aieos_coding.trace(raw,0)})
        self.assertIn(('Lecture','actual.py'),rows)
        self.assertNotIn('allowed.py',str(rows))
        self.assertNotIn('private',str(rows))

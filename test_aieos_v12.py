import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from aieos_conversations import Conversations
from aieos_mcp import Gateway
from aieos_memory import ProjectMemory
from aieos_orchestrator import intent_for, intent_label, scope_limits
from benchmarks.embedding_probe import nearest, rrf, unit


class V12Tests(unittest.TestCase):
    def test_reviewed_intents_and_execution_constraints(self):
        prompts = [
            'Y a-t-il des failles dans mon backend ?',
            'Écris des tests pour le service de paiement.',
            'Pourquoi mon API FastAPI renvoie une erreur 500 ?',
            'Mon application est-elle utilisable hors ligne avec un service worker ?',
        ]
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertIn(intent_for({'prompt':prompt},[]),('project','complex'))
        self.assertFalse(scope_limits(prompts[-1])[0])
        self.assertTrue(scope_limits('Analyse notre application hors ligne.')[0])
        self.assertTrue(scope_limits('Review the backend. No cloud calls.')[0])

    def test_classifier_schema_cannot_request_permissions(self):
        def reply(text, **kw):
            return intent_label({'done':True,'done_reason':'stop','message':{'content':text},**kw},'test:fixture')
        self.assertEqual(reply('{"intent":"project"}'),'project')
        self.assertIsNone(reply('{"intent":"project","allow_cloud":true}'))
        self.assertIsNone(reply('{"intent":"coding"}'))
        self.assertIsNone(reply('"project"'))

    def test_exact_vectors_and_rrf(self):
        query = unit([2,0])
        self.assertEqual(nearest(query,[('same',unit([1,0])),('opposite',unit([-1,0]))]),['same'])
        self.assertEqual(rrf(['first','shared','shared'],['other','shared']),['shared','first','other'])

    @unittest.skipUnless(shutil.which('git'),'Git required for exclusion fixture')
    def test_gateway_late_excerpts_and_memory_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            self.check_gateway(Path(folder))

    def check_gateway(self,folder):
        project, foreign = (folder/name for name in ('project','foreign'))
        project.mkdir()
        foreign.mkdir()
        git_env = {k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
        subprocess.run(['git','-c','init.templateDir=','init','-q'],cwd=project,env=git_env,check=True)
        (project/'.gitignore').write_text('ignored.py\n',encoding='utf-8')
        (project/'ignored.py').write_text('def normalize_invoice(): return "ignored"\n',encoding='utf-8')
        (project/'main.py').write_text('# use header\n'*1250+'def normalize_invoice(): return 5\n',encoding='utf-8')
        (project/'config.py').write_text('password = "SYNTHETIC-'+'CANARY-12345"\nnormalize_invoice=3\n',
                                        encoding='utf-8')
        registry, database = folder/'registry.json',folder/'conversations.sqlite3'
        registry.write_text(json.dumps({'A':str(project),'B':str(foreign)}),encoding='utf-8')
        memory = ProjectMemory(Conversations(database))

        def save(name,root,body,**extra):
            return memory.save(name,root,dict(topic='invoice retention',source='synthetic reference',
                               category='semantic',evidence='verified',body=body,confirmed=True,**extra))

        stale=save('A',project,'Invoice retention 90 days')
        active=save('A',project,'Invoice retention 15 days',replace=stale)
        other=save('B',foreign,'Invoice retention 99 days')
        gateway = Gateway('A',project,registry,database,[stale,active,other])
        excerpts = gateway.search_code('normalize_invoice')['excerpts']
        self.assertEqual([part['path'] for part in excerpts],['main.py'])
        self.assertEqual(excerpts[0]['match_line'],1251)
        self.assertEqual(excerpts[0]['symbol'],'normalize_invoice')
        self.assertEqual([r['id'] for r in gateway.recall('invoice retention')['memories']],[active])
        memory.delete('A',project,active)
        self.assertEqual(gateway.recall('invoice retention')['memories'],[])
        registry.write_text(json.dumps({'A':str(foreign)}),encoding='utf-8')
        with self.assertRaises(ValueError):
            gateway.search_code('normalize_invoice')

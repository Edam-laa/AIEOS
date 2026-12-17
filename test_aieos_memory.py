import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from contextlib import closing
from unittest.mock import patch

from aieos_conversations import Conversations
from aieos_memory import ProjectMemory
from aieos_web import Server


class ProjectMemoryTests(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.path = self.root/'memory.sqlite3'
        self.store = Conversations(self.path)
        self.memory = ProjectMemory(self.store)
        self.note = {'topic':'retention','body':'Télémétrie conservée 15 jours','category':'semantic',
                     'evidence':'verified','source':'Test synthétique A','confirmed':True}

    def test_scope_replacement_and_deletion_are_atomic(self):
        other_root = self.root/'other'
        other_root.mkdir()
        first = self.memory.save('A',self.root,self.note)
        self.assertEqual(self.memory.save('A',self.root,self.note),first)
        with self.assertRaises(ValueError):
            self.memory.save('A',self.root,{**self.note,'topic':'same-body'})
        self.assertEqual(self.memory.find('B',self.root,'telemetrie'),[])
        self.assertEqual(self.memory.find('A',other_root,'telemetrie'),[])
        other = self.memory.save('B',self.root,{**self.note,'body':'Télémétrie conservée 90 jours'})
        with self.assertRaises(ValueError):
            self.memory.delete('A',self.root,other)
        with self.assertRaises(ValueError):
            self.memory.save('A',self.root,{**self.note,'body':'Révision', 'replace':other})
        second = self.memory.save('A',self.root,{**self.note,'body':'Durée validée 20 jours','replace':first})
        restarted = ProjectMemory(Conversations(self.path))
        self.assertEqual(restarted.find('A',self.root,'telemetrie'),[])
        self.assertEqual([r['id'] for r in restarted.find('A',self.root,'durée')],[second])
        self.assertIsNotNone(restarted.find('A',self.root,'')[-1]['replaced'])
        restarted.delete('A',self.root,second)
        self.assertEqual(restarted.find('A',self.root,'durée'),[])
        self.assertEqual([r['id'] for r in restarted.find('B',self.root,'telemetrie')],[other])

    def test_secrets_and_foreign_conversation_rejected(self):
        foreign = self.store.create('B',self.root)
        for change in ({'body':'Authorization: Bearer ' + 'x'*30},
                       {'source':'password = ' + 'z'*12},
                       {'conversation':foreign},
                       {'confirmed':False}):
            with self.assertRaises(ValueError):
                self.memory.save('A',self.root,{**self.note,**change})
        self.assertEqual(self.memory.find('A',self.root,''),[])

    def test_migration_preserves_old_conversation_and_blob(self):
        old = self.root/'legacy.sqlite3'
        source = self.store.create('A',self.root)
        with closing(sqlite3.connect(self.path)) as db, closing(sqlite3.connect(old)) as clone:
            db.execute('INSERT INTO blobs VALUES (?,?)', ('fixture',b'piece jointe'))
            db.commit()
            db.backup(clone)
        with closing(sqlite3.connect(old)) as clone:
            clone.executescript('DROP TABLE project_memory; DROP TABLE project_memory_fts;')
        new = Conversations(old)
        ProjectMemory(new)
        self.assertEqual(new.conversation(source)['project'],'A')
        with new.db() as db:
            self.assertEqual(db.execute('SELECT data FROM blobs').fetchone()[0],b'piece jointe')
            self.assertEqual(db.execute('PRAGMA quick_check').fetchone()[0],'ok')

    def test_synthesis_isolated_from_conversations_and_cloud(self):
        ident = self.memory.save('A',self.root,self.note)
        model = {'model':'mock-local','completion':True,'efforts':['off']}
        with patch('aieos_web.project_root',return_value=self.root), patch('aieos_web.LocalProvider') as factory:
            provider = factory.return_value
            provider.stream_chat.return_value = {'done':True,'done_reason':'stop','prompt_eval_count':90,
                'eval_count':5,'message':{'content':f'15 jours [{ident}].'}}
            with Server(('127.0.0.1',0),None,db=self.path,work_root=self.root,
                        discovery=lambda **kw: {'local':[model],'codex':[]}) as server:
                initial = server.recall({'project':'A','query':'Télémétrie'})
                self.assertEqual(initial['local_calls'],0)
                factory.assert_not_called()
                result = server.recall({'project':'A','query':'Télémétrie','synthesize':True})
                self.assertEqual(result['answer'],f'15 jours [{ident}].')
                self.assertEqual(result['cloud_calls'],0)
                messages, tools = provider.stream_chat.call_args.args
                self.assertEqual(tools,[])
                self.assertEqual(json.loads(messages[-1]['content'])['memories'][0]['id'],ident)
                self.assertEqual(server.sessions.list(),[])
                empty = server.recall({'project':'B','query':'Télémétrie','synthesize':True})
                self.assertEqual(empty['local_calls'],0)

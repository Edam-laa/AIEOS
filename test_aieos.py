import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from aieos import *

class Fake:
    def __init__(self,model,decision='local'): self.model=model; self.decision=decision
    def generate(self,prompt,system,schema=None): return Result(json.dumps({'route':self.decision}) if schema else 'Text result',{'model':self.model})

class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.path=Path(self.temp.name)/'test.db'; self.db=connect(self.path)
    def tearDown(self): self.db.close(); self.temp.cleanup()
    def add(self,model=MODELS[0],mode='auto'): return submit(self.db,'test','A task',model,mode)
    def row(self,j): return self.db.execute('SELECT * FROM jobs WHERE id=?',(j,)).fetchone()
    def test_local(self):
        j=self.add(); self.assertEqual(run_one(self.db,Fake),j); self.assertEqual(self.row(j)['status'],'completed')
    def test_no_cloud(self):
        for category in ['engineering','research','action']:
            j=self.add(); run_one(self.db,lambda m:Fake(m,category)); self.assertEqual(self.row(j)['status'],'needs_review'); self.assertIsNone(self.row(j)['result'])
    def test_switch(self):
        j=self.add(MODELS[1]); run_one(self.db,Fake); self.assertEqual(json.loads(self.row(j)['metrics'])['execution']['model'],MODELS[1])
    def test_claim_recovery(self):
        with patch('aieos.now', return_value='2026-12-15T12:00:00+00:00'), patch(
            'aieos.uuid.uuid4', side_effect=[uuid.UUID(int=2), uuid.UUID(int=1)]
        ):
            j=self.add()
            self.add()
        self.assertEqual(claim(self.db)['id'],j); db2=connect(self.path)
        try: self.assertIsNone(claim(db2)); self.assertEqual(recover(db2,j),1); self.assertEqual(claim(db2)['id'],j)
        finally: db2.close()
    def test_bad_output(self):
        j=self.add(); run_one(self.db,lambda m:Fake(m,'wrong')); self.assertEqual(self.row(j)['status'],'failed')
    def test_failed_provider(self):
        j=self.add();
        def fail(m): raise ConnectionError('offline')
        run_one(self.db,fail); self.assertEqual(self.row(j)['status'],'failed'); self.assertIsNone(run_one(self.db,Fake))
    def test_prompt_cap(self):
        with self.assertRaises(ValueError): submit(self.db,'test','a'*6001,MODELS[0],'auto')
    def test_persistence(self):
        j=self.add(); self.db.close(); self.db=connect(self.path); self.assertEqual(self.row(j)['status'],'queued')
    def test_explicit_local(self):
        j=self.add(mode='local'); run_one(self.db,lambda m:Fake(m,'action')); self.assertEqual(self.row(j)['status'],'completed')

if __name__=='__main__': unittest.main()

import json
import sys
import unittest
from unittest.mock import patch
from test_aieos import Tests as BaseTests, Fake
from aieos import OllamaProvider, MODELS, DEFAULT_MODEL, KEEP_ALIVE, run_one, route
from codex_quota import read_quota, normalize, QuotaProbeError

class RouterTests(unittest.TestCase):
    def test_default(self):
        self.assertEqual(DEFAULT_MODEL, MODELS[1])
    @patch('aieos.request')
    def test_switch_and_keep_alive(self,req):
        req.side_effect=[{'models':[{'name':MODELS[0]},{'name':'unrelated'}]}, {'done':True}, {'done':True,'message':{'content':'{"route":"local"}'}}]
        decision,_=route(OllamaProvider(MODELS[1]),'test')
        self.assertEqual(decision,'local')
        self.assertEqual(req.call_args_list[1].args,('/api/generate',{'model':MODELS[0],'keep_alive':0,'stream':False}))
        self.assertEqual(req.call_args_list[2].args[1]['keep_alive'],KEEP_ALIVE)
    @patch('aieos.request')
    def test_same_model_not_unloaded(self,req):
        req.side_effect=[{'models':[{'name':MODELS[1]}]}, {'done':True,'message':{'content':'{"route":"local"}'}}]
        route(OllamaProvider(MODELS[1]),'test')
        self.assertEqual(req.call_count,2)
    def test_fallback(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from aieos import connect,submit
        with TemporaryDirectory() as t:
            db=connect(Path(t)/'t.db')
            try:
                j=submit(db,'demo','test',MODELS[1],'auto')
                def factory(m):
                    if m==MODELS[1]: raise ConnectionError('offline')
                    return Fake(m)
                run_one(db,factory)
                row=db.execute('SELECT * FROM jobs WHERE id=?',(j,)).fetchone()
                self.assertEqual(row['status'],'completed')
                self.assertEqual(json.loads(row['metrics'])['fallback']['to'],MODELS[0])
            finally: db.close()

class QuotaTests(unittest.TestCase):
    def test_normalize(self):
        r=normalize({'rateLimits':{'limitId':'codex','primary':{'usedPercent':75,'resetsAt':1730947200},'secondary':None}})
        self.assertEqual(r['windows'][0]['remaining_percent'],25)
    def test_unknown(self):
        with self.assertRaises(QuotaProbeError): normalize({'rateLimits':{'primary':{'usedPercent':None}}})
    def test_protocol(self):
        server='''import sys,json\nfor line in sys.stdin:\n m=json.loads(line)\n if m['method']=='initialize': print(json.dumps({'id':0,'result':{}}),flush=True)\n elif m['method']=='initialized': continue\n elif m['method']=='account/rateLimits/read': print(json.dumps({'id':6,'result':{'rateLimits':{'limitId':'codex','primary':{'usedPercent':42}}}}),flush=True)\n else: raise RuntimeError('unexpected method')\n'''
        r=read_quota([sys.executable,'-u','-c',server],timeout=5)
        self.assertEqual(r['windows'][0]['remaining_percent'],58)
    def test_timeout(self):
        with self.assertRaises(QuotaProbeError): read_quota([sys.executable,'-u','-c','import time; time.sleep(4)'],timeout=.1)

del BaseTests  # prevent duplicate discovery of imported TestCase

"""Independent acceptance tests for the AIEOS compact mission history feature."""
import json
from pathlib import Path
import shutil
import uuid
import unittest
import aieos_mission as mission

class ReceiptHistoryTests(unittest.TestCase):
    def setUp(self):
        # Synthetic data only. Inherit the workspace ACL rather than creating
        # a Windows owner-only (0o700) tempfile directory under restricted token.
        self.root = Path(__file__).resolve().parent / ('receipt_fixture_' + uuid.uuid4().hex)
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        for i in range(3):
            data = {'mission_id':f'mission-{i}', 'project':'AIEOS', 'engine':'local',
                    'status':'local_answered', 'created_utc':f'2026-12-15T00:0{i}:00+00:00',
                    'prompt':'private prompt', 'result':{'answer':'private full answer'}}
            (self.root/f'{i}.json').write_text(json.dumps(data), encoding='utf-8')
    def test_latest_first(self):
        self.assertEqual([x['mission_id'] for x in mission.list_receipts(self.root,limit=2)], ['mission-2','mission-1'])
    def test_compact_fields(self):
        rows = mission.list_receipts(self.root,limit=1)
        self.assertEqual(rows[0], {'mission_id':'mission-2','project':'AIEOS','engine':'local',
                         'status':'local_answered','created_utc':'2026-12-15T00:02:00+00:00'})
    def test_skip_corrupt(self):
        (self.root/'bad.json').write_text('bad JSON',encoding='utf-8')
        (self.root/'array.json').write_text('[]',encoding='utf-8')
        self.assertEqual(len(mission.list_receipts(self.root,limit=10)),3)
    def test_missing_directory(self):
        self.assertEqual(mission.list_receipts(self.root/'missing',limit=10),[])
    def test_bad_limit(self):
        for limit in (0,-1,101):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                mission.list_receipts(self.root,limit=limit)

if __name__=='__main__': unittest.main()

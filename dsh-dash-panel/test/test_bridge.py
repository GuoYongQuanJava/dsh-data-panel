import os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'dashboard'))

SAMPLE = b'FileType=text/acmi/tacview\nFileVersion=2.2\n#0\nA01,T=120|31|10\n#1\nA01,T=121|32|20\n#2\nA01,T=122|33|30\n'

class Panel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root/'实验.acmi'
        self.path.write_bytes(SAMPLE)
        self.assertTrue((Path(sys.path[0])/'bridge.py').is_file(), 'Missing panel bridge')
        import bridge
        self.b = bridge
        self.enterContext(patch.dict(os.environ, ACMI_HISTORY_DB=str(self.root/'test.db')))
        self.panel = bridge.Panel(self.root, 'one')
        self.item = self.panel.command(dict(action="load", path=self.path.name))
        self.id = self.item['history_id']

    def test_summary_compare_and_chart(self):
        self.assertEqual(self.item['points'], 3)
        self.assertEqual(self.item['statistics']['高度 (m)']['mean'],20)
        self.panel.command(dict(action='chart',view='bar',group='A01',start=1,end=2))
        self.assertEqual(self.panel.state()['chart']['view'],'bar')
        with self.assertRaises(ValueError):
            self.panel.command(dict(action='chart',metric='unknown'))
        result = self.panel.command(dict(action='compare', ids=[self.id,self.id]))
        self.assertEqual([s['points'] for s in result], [3,3])
        self.assertEqual(len(self.panel.command(dict(action='history'))),1)

    def test_scope_and_resume(self):
        self.assertIsNone(self.b.Panel(self.root,'two').state()['key'])
        self.assertEqual(self.b.Panel(self.root,'one').command(dict(action='summary'))['points'],3)
        with self.assertRaises(ValueError):
            self.panel.command(dict(action='load',path='../outside.acmi'))

    def test_replay_cannot_resurrect_deleted_record(self):
        stale = self.b.store.read(self.id)
        self.b.store.delete(self.id)
        with self.assertRaises(ValueError):
            self.panel.restore(stale)
        self.assertIsNone(self.panel.state()['key'])
        self.assertFalse(any(r.get('history_id')==self.id for r in self.b.app.CACHE.values()))

    def test_copy_only_delete(self):
        row = self.b.store.read(self.id)
        self.assertIsNone(row["source"])
        self.panel.command(dict(action="request_delete",id=self.id))
        self.assertTrue(self.b.store.read(self.id))
        client = self.b.routes(self.panel,"host-only").test_client()
        self.assertEqual(client.post("/control",json={"action":"summary"}).status_code,403)
        self.assertEqual(client.delete("/history/"+self.id).status_code,403)
        with self.b.store.database() as db:
            db.execute("UPDATE uploads SET source=? WHERE id=?", ('legacy path',self.id))
        response = client.delete("/history/"+self.id,headers={"X-Confirm-History":self.id})
        self.assertEqual(response.json,{"deleted":True})
        self.assertEqual(self.path.read_bytes(),SAMPLE)
        self.assertIsNone(self.panel.state()["key"])
        self.assertEqual(self.panel.command(dict(action="history")),[])

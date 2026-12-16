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

    def test_cancel_and_confirm(self):
        moved = []
        def recycle(path):
            moved.append(path)
            path.rename(self.root/'recycled')
        with patch.object(self.b.native,'recycle',recycle), patch.object(self.b.native,'confirm',return_value=False) as confirm:
            self.panel.command(dict(action='request_delete',id=self.id))
            self.assertFalse(confirm.called)
            self.assertFalse(self.panel.remove(self.id))
            self.assertIn(str(self.path), confirm.call_args.args[0])
            self.assertTrue(self.path.exists())
            self.assertEqual(len(self.panel.command(dict(action='history'))),1)
            confirm.return_value=True
            self.assertTrue(self.panel.remove(self.id))
        self.assertEqual(moved,[self.path])
        self.assertIsNone(self.panel.state()['key'])
        self.assertEqual(self.panel.command(dict(action='history')),[])

    def test_replaced_file_is_not_recycled(self):
        other = self.root/'other.acmi'
        other.write_bytes(SAMPLE)
        other.replace(self.path)
        with patch.object(self.b.native,'confirm',return_value=True), patch.object(self.b.native,'recycle') as recycle:
            self.panel.remove(self.id)
            recycle.assert_not_called()
        self.assertEqual(self.path.read_bytes(),SAMPLE)

    def test_changed_after_confirmation_and_recycle_failure_keep_history(self):
        def changed(text):
            self.path.write_bytes(b'changed')
            return True
        with patch.object(self.b.native,'confirm',side_effect=changed), patch.object(self.b.native,'recycle') as recycle:
            with self.assertRaises(ValueError):
                self.panel.remove(self.id)
            recycle.assert_not_called()
        self.assertEqual(len(self.panel.command(dict(action='history'))),1)


    def test_control_key_and_selection_ticket(self):
        client = self.b.routes(self.panel, 'host-only').test_client()
        self.assertEqual(client.post('/control', json={'action':'summary'}).status_code,403)
        self.assertEqual(client.post('/control', json={'action':'summary'},
            headers={'X-Panel-Host':'host-only'}).json['points'],3)
        self.assertEqual(client.post('/selected',json={'ticket':'fake'}).status_code,400)
        with patch.object(self.b.native,'choose',return_value=self.path):
            chosen = client.post('/pick').json
        self.assertEqual(chosen['name'],'实验.acmi')
        response = client.post('/selected',json=chosen)
        self.assertIn(b'"history_id"', response.data)
        self.assertEqual(client.post('/selected',json=chosen).status_code,400)
        with patch.object(self.b.native,'confirm',return_value=False):
            self.assertEqual(client.delete('/history/'+self.id).json,{'deleted':False})
        self.assertTrue(self.path.exists())


import json
from pathlib import Path
import tempfile
import unittest
from wecom_bulk.orders import Orders, OrcaRejected


class FakeOrca:
    def __init__(self, error=None):self.calls=[];self.error=error
    def owner(self):return {'bot_id':'bot1','bot_name':'测试主理人','session_id':'s1'}
    def call(self,*args):
        self.calls.append(args)
        if args[:2]==('agent','send'):
            if self.error:raise self.error
            return {'receipt':{'requestId':'receipt1'}}
        return {}


class OrderChecks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.source=self.root/'export';self.source.mkdir()
        (self.source/'manifest.json').write_text(json.dumps({'outcome':'completed','test':1}))
        (self.source/'聊天记录.md').write_text('same message\nsame message',encoding='utf8')
        self.orders=Orders(self.root/'data')
    def tearDown(self):self.temp.cleanup()
    def add(self):return self.orders.add(self.source,title='test')
    def test_local_snapshot_preserves_duplicates_and_does_not_send(self):
        order,batch=self.add()
        self.assertEqual(batch['delivery'],'local_only')
        self.assertEqual((Path(batch['folder'])/'聊天记录.md').read_text(encoding='utf8'),'same message\nsame message')
        (self.source/'聊天记录.md').write_text('changed')
        self.assertIn('same message',(Path(batch['folder'])/'聊天记录.md').read_text())
    def test_same_batch_and_accepted_send_reused(self):
        order,batch=self.add();cli=FakeOrca()
        self.orders.send(order['id'],batch['id'],cli)
        again,b=self.orders.add(self.source,order_id=order['id'])
        self.assertEqual(b['id'],batch['id'])
        self.orders.send(order['id'],batch['id'],cli)
        self.assertEqual(sum(c[:2]==('agent','send') for c in cli.calls),1)
        self.assertEqual(Orders(self.root/'data').load(order['id'])['binding']['session_id'],'s1')
    def test_uncertain_outcome_blocks_resend(self):
        order,batch=self.add();cli=FakeOrca(TimeoutError())
        with self.assertRaises(TimeoutError):self.orders.send(order['id'],batch['id'],cli)
        with self.assertRaisesRegex(RuntimeError,'结果未知'):self.orders.send(order['id'],batch['id'],FakeOrca())
    def test_explicit_rejection_persisted(self):
        order,batch=self.add()
        with self.assertRaises(OrcaRejected):self.orders.send(order['id'],batch['id'],FakeOrca(OrcaRejected('not running')))
        self.assertEqual(self.orders.load(order['id'])['batches'][0]['delivery'],'rejected')
    def test_partial_export_refused(self):
        (self.source/'manifest.json').write_text(json.dumps({'outcome':'cancelled'}))
        with self.assertRaises(ValueError):self.add()

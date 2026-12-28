import json
from pathlib import Path
import tempfile
import unittest
from wecom_bulk.projects import Projects, inventory
from wecom_bulk.orders import OrcaRejected


class FakeCLI:
    def __init__(self):self.sends=[];self.failure=None;self.entry=None
    def owner(self):return {'bot_id':'bot','bot_name':'测试主理人','session_id':'home'}
    def call(self,*args):
        if args[:2]==('agent','send'):
            self.sends.append(args)
            if self.failure:raise self.failure
            return {'receipt':{'requestId':'request1'}}
        if args[:2]==('agent','read'):return {'orcaSessionId':'home','entries':[self.entry] if self.entry else []}
        if args[:2]==('agent','wait'):return {'status':'done','outcome':'success'}
        if args[:3]==('bot','item','list'):return {'items':[]}
        return {}


class ProjectChecks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.base=Path(self.temp.name)
        self.store=Projects(self.base/'software');self.source=self.base/'source';self.source.mkdir()
        self.write_source(1)
        self.parent=self.base/'work';self.parent.mkdir()
    def tearDown(self):self.temp.cleanup()
    def write_source(self,number):
        (self.source/'manifest.json').write_text(json.dumps({'outcome':'completed','test':number,'messages':[]}),encoding='utf8')
        (self.source/'聊天记录.md').write_text('重复消息\n重复消息\n'+str(number),encoding='utf8')
    def project(self,name='A'):return self.store.register(self.parent,create_name=name)
    def test_snapshot_idempotence_and_folder_scope(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'ordinary')
        b=self.store.archive(p['id'],self.source,'ordinary')
        self.assertEqual(a['id'],b['id']);self.assertEqual(len(self.store.get(p['id'])['batches']),1)
        self.assertEqual(set(x.name for x in Path(p['root']).iterdir()),{'客户资料'})
        self.assertIn('重复消息\n重复消息',(self.store.batch_folder(p['id'],a)/'聊天记录.md').read_text(encoding='utf8'))
    def test_project_switch_does_not_mix_batches(self):
        a=self.project();b=self.project('B');self.store.archive(a['id'],self.source,'merged')
        self.write_source(2);self.store.archive(b['id'],self.source,'ordinary')
        self.assertEqual(len(self.store.get(a['id'])['batches']),1)
        self.assertEqual(self.store.read()['last_project'],b['id'])
    def test_batch_send_is_one_notification_and_no_duplicate(self):
        p=self.project();ids=[]
        for n in (1,2,3):
            self.write_source(n);ids.append(self.store.archive(p['id'],self.source,'ordinary',send_checked=True)['id'])
        cli=FakeCLI();self.store.send(p['id'],ids,cli);self.store.send(p['id'],ids,cli)
        self.assertEqual(len(cli.sends),1);self.assertEqual(self.store.pending(p['id']),[])
        self.assertEqual([b['delivery'] for b in self.store.get(p['id'])['batches']],['accepted']*3)
        self.assertTrue(Projects(self.base/'software').read()['send_checked'])
    def test_unselected_batches_remain_pending(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'merged');self.write_source(2)
        b=self.store.archive(p['id'],self.source,'ordinary');self.store.send(p['id'],[b['id']],FakeCLI())
        self.assertEqual([x['id'] for x in self.store.pending(p['id'])],[a['id']])
    def test_unknown_outcome_blocks_all_project_sends(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'ordinary');cli=FakeCLI();cli.failure=TimeoutError()
        with self.assertRaises(RuntimeError):self.store.send(p['id'],[a['id']],cli)
        self.write_source(2);b=self.store.archive(p['id'],self.source,'ordinary')
        with self.assertRaisesRegex(ValueError,'结果未知'):self.store.send(p['id'],[b['id']],FakeCLI())
    def test_unknown_can_be_reconciled_without_resend(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'ordinary');cli=FakeCLI();cli.failure=TimeoutError()
        with self.assertRaises(RuntimeError):self.store.send(p['id'],[a['id']],cli)
        n=self.store.get(p['id'])['notifications'][0];cli.failure=None;cli.entry={'role':'user','text':n['body']}
        self.store.reconcile(p['id'],cli)
        self.assertEqual(self.store.get(p['id'])['batches'][0]['delivery'],'accepted')
        self.assertEqual(len(cli.sends),1)
    def test_processed_requires_exact_receipt_and_successful_turn(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'ordinary');cli=FakeCLI();self.store.send(p['id'],[a['id']],cli)
        project=self.store.get(p['id']);n=project['notifications'][0]
        receipt={'project_id':p['id'],'notification_id':n['id'],'batch_ids':n['batch_ids'],'token':'wrong','status':'processed'}
        Path(n['receipt_file']).write_text(json.dumps(receipt))
        self.assertEqual(self.store.reconcile(p['id'],cli)['batches'][0]['delivery'],'accepted')
        receipt['token']=n['token'];Path(n['receipt_file']).write_text(json.dumps(receipt))
        self.assertEqual(self.store.reconcile(p['id'],cli)['batches'][0]['delivery'],'processed')
    def test_move_preserves_identity_and_binding(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'ordinary');self.store.send(p['id'],[a['id']],FakeCLI())
        moved=self.parent/'moved';Path(p['root']).rename(moved)
        with self.assertRaises(ValueError):self.store.project_root(self.store.get(p['id']))
        relocated=self.store.relocate(p['id'],moved)
        self.assertEqual(relocated['binding']['session_id'],'home')
        self.assertTrue(self.store.batch_folder(p['id'],a).is_dir())
    def test_modified_resource_or_missing_file_is_refused(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'ordinary')
        (self.store.batch_folder(p['id'],a)/'聊天记录.md').write_text('changed')
        with self.assertRaises(ValueError):self.store.send(p['id'],[a['id']],FakeCLI())
    def test_explicit_failure_preserves_files(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'ordinary');cli=FakeCLI();cli.failure=OrcaRejected('offline')
        with self.assertRaises(OrcaRejected):self.store.send(p['id'],[a['id']],cli)
        self.assertEqual(self.store.get(p['id'])['batches'][0]['delivery'],'rejected')
        self.assertTrue(self.store.batch_folder(p['id'],a).is_dir())
    def test_source_resource_must_match_export_manifest_hash(self):
        import hashlib
        p=self.project();(self.source/'attachments').mkdir()
        asset=self.source/'attachments'/'sample.txt';asset.write_text('original')
        digest=hashlib.sha256(asset.read_bytes()).hexdigest()
        (self.source/'manifest.json').write_text(json.dumps({'outcome':'completed','messages':[{'assets':[
            {'status':'success','path':'attachments/sample.txt','sha256':digest}]}]}))
        asset.write_text('modified')
        with self.assertRaisesRegex(ValueError,'SHA-256'):self.store.archive(p['id'],self.source,'ordinary')
    def test_ambiguous_cli_error_is_not_treated_as_rejected(self):
        p=self.project();a=self.store.archive(p['id'],self.source,'ordinary');cli=FakeCLI()
        cli.failure=OrcaRejected('transport uncertain',definite=False)
        with self.assertRaises(OrcaRejected):self.store.send(p['id'],[a['id']],cli)
        self.assertEqual(self.store.get(p['id'])['batches'][0]['delivery'],'uncertain')
    def test_large_batch_selection_uses_one_short_notification(self):
        p=self.project();ids=[]
        for n in range(80):
            self.write_source(n);ids.append(self.store.archive(p['id'],self.source,'ordinary')['id'])
        cli=FakeCLI();self.store.send(p['id'],ids,cli)
        self.assertEqual(len(cli.sends),1)
        self.assertLess(len(cli.sends[0][-1]),14000)
        files=list((self.store.state/'project-notifications').glob('*.txt'))
        self.assertEqual(len(files),1)
        self.assertTrue(all(ident in files[0].read_text(encoding='utf8') for ident in ids))

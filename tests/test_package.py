import hashlib,json,tempfile,unittest,zipfile
from pathlib import Path
from PIL import Image
from unittest.mock import patch
from wecom_bulk.package import build_package,material_files
from wecom_bulk.export import _save
from wecom_export.archive import Asset

class PortablePackageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.source=self.base/'source';self.source.mkdir()
        (self.source/'images').mkdir();Image.new('RGB',(12,8),'blue').save(self.source/'images/a.jpg')
        self.digest=hashlib.sha256((self.source/'images/a.jpg').read_bytes()).hexdigest()
        self.manifest={'title':'test','counts':{'messages':2},'messages':[
            {'id':'1','text':'重复消息','assets':[{'path':'images/a.jpg','status':'success','kind':'image','sha256':self.digest}],'children':[]},
            {'id':'2','text':'重复消息','assets':[],'children':[]}], 'source':{'private_local_path':'C:/private'}}
        self.write()
        (self.source/'聊天记录.md').write_text('# test\n![image](images/a.jpg)\n',encoding='utf8')
        (self.source/'unrelated-secret.txt').write_text('do not package')
    def write(self):(self.source/'manifest.json').write_text(json.dumps(self.manifest),encoding='utf8')
    def test_folder_and_zip_are_independent_and_minimal(self):
        folder=Path(build_package(self.source,self.base/'output'))
        archive=build_package(self.source,self.base/'output','zip')
        with zipfile.ZipFile(archive) as z:z.extractall(self.base/'unpacked')
        extracted=next((self.base/'unpacked').iterdir());material_files(extracted)
        result=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
        self.assertNotIn('source',result);self.assertEqual(len(result['messages']),2)
        self.assertFalse((folder/'unrelated-secret.txt').exists())
    def test_missing_resource_blocks_success(self):
        (self.source/'images/a.jpg').unlink()
        with self.assertRaises(ValueError):build_package(self.source,self.base/'output')
    def test_failed_copy_requires_repair_before_packaging(self):
        self.manifest["messages"][0]["assets"][0]["status"]="failed";self.write()
        with self.assertRaises(ValueError):build_package(self.source,self.base/"output")
    def test_corruption_blocks_success(self):
        (self.source/'images/a.jpg').write_bytes(b'changed')
        with self.assertRaises(ValueError):build_package(self.source,self.base/'output')
    def test_unsafe_reference_blocks_success(self):
        self.manifest['messages'][0]['assets'][0]['path']='../secret.txt';self.write()
        with self.assertRaises(ValueError):build_package(self.source,self.base/'output')
    def test_markdown_wrong_image_reference_blocks_success(self):
        (self.source/'聊天记录.md').write_text('![image](images/wrong.jpg)',encoding='utf8')
        with self.assertRaises(ValueError):build_package(self.source,self.base/'output')
    def test_copy_into_source_rejected(self):
        with self.assertRaises(ValueError):build_package(self.source,self.source/'package')
    def test_supplement_creates_missing_asset_directory(self):
        from types import SimpleNamespace
        root=self.base/'working';root.mkdir();asset=Asset('image','test')
        content=self.source/'images/a.jpg'
        selected={'path':content,'sha256':self.digest,'md5':hashlib.md5(content.read_bytes()).hexdigest()}
        _save(SimpleNamespace(root=root),selected,asset,'0001',None)
        self.assertEqual(asset.status,'success');self.assertEqual((root/asset.path).read_bytes(),content.read_bytes())
if __name__=='__main__':unittest.main()

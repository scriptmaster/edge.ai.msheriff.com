from web_client import client_for, config_for, extensions_for
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from hf_models import HuggingFaceModels
from model import ModelError
from catalog import Catalog
from app import create_app

class HFTest(unittest.TestCase):
 def test_bad_repository_rejected_before_network(self):
  hf=HuggingFaceModels('/missing')
  for repo in ['https://evil.test/a','../secret','owner/../file',None]:
   with self.assertRaises(ModelError):hf.files(repo)
 def test_files_are_size_and_checksum_filtered(self):
  hf=HuggingFaceModels('/missing')
  hf.get=lambda path:{'sha':'a'*40,'siblings':[{'rfilename':'model.gguf','size':20,'lfs':{'sha256':'b'*64}},{'rfilename':'too-big.gguf','size':4000000000,'lfs':{'sha256':'b'*64}},{'rfilename':'script.py','size':10}]}
  self.assertEqual([item['filename'] for item in hf.files('owner/model')['files']],['model.gguf'])
 def test_verified_download_registers_without_loading(self):
  data=b'GGUFtest';checksum=hashlib.sha256(data).hexdigest()
  with tempfile.TemporaryDirectory() as folder:
   hf=HuggingFaceModels(folder)
   with patch('urllib.request.urlopen',return_value=io.BytesIO(data)):
    hf.download({'repo':'owner/model','revision':'a'*40},{'filename':'model.gguf','bytes':len(data),'sha256':checksum})
   self.assertEqual(hf.status()['state'],'complete')
   registry=json.loads((Path(folder)/'downloaded-models.json').read_text())
   self.assertEqual(registry['F']['name'],'owner/model')
   self.assertEqual(hf.status()['model'],'Model F')
 def test_bad_checksum_cannot_register(self):
  with tempfile.TemporaryDirectory() as folder:
   hf=HuggingFaceModels(folder)
   with patch('urllib.request.urlopen',return_value=io.BytesIO(b'GGUFtest')):
    hf.download({'repo':'owner/model','revision':'a'*40},{'filename':'model.gguf','bytes':8,'sha256':'f'*64})
   self.assertEqual(hf.status()['state'],'error')
   self.assertFalse((Path(folder)/'downloaded-models.json').exists())
   self.assertEqual(list((Path(folder)/'models').glob('*.partial')),[])
 def test_search_is_admin_only(self):
  with tempfile.TemporaryDirectory() as folder:
   app=create_app({'AUTH_DB':str(Path(folder)/'auth.sqlite'),'EDGE_AUTH_SECRET':'test'*16},controller=Catalog('/missing','/missing'))
   client=client_for(app)
   for route in ['/api/models/search?q=LiquidAI','/api/models/files?repo=LiquidAI/model','/api/models/download']:
    self.assertEqual(client.get(route).status_code,401)
 def test_already_loaded_large_model_does_not_reload(self):
  model=Catalog('/missing','/missing');model.selected='E';model.state='loaded'
  with patch('subprocess.Popen') as start:
   self.assertEqual(model.load()['state'],'loaded')
   start.assert_not_called()

 def test_cached_download_is_idempotent(self):
  data=b'GGUFtest';checksum=hashlib.sha256(data).hexdigest()
  with tempfile.TemporaryDirectory() as folder:
   hf=HuggingFaceModels(folder)
   file={'filename':'model.gguf','bytes':len(data),'sha256':checksum}
   metadata={'repo':'owner/model','revision':'a'*40,'files':[file]}
   with patch('urllib.request.urlopen',return_value=io.BytesIO(data)):
    hf.download(metadata,file)
   hf.files=lambda repo:metadata
   with patch('threading.Thread') as thread:
    result=hf.start('owner/model','model.gguf')
    self.assertEqual(result['model'],'Model F')
    thread.assert_not_called()

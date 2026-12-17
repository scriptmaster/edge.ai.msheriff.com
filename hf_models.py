"""Admin-only Hugging Face discovery and bounded, checksum-verified downloads."""
import hashlib
import json
import os
import re
import shutil
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from model import ModelError

MAX_BYTES = 3_000_000_000
REPO = re.compile(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*')

class HuggingFaceModels:
 def __init__(self,state):
  self.state=Path(state);self.lock=threading.Lock();self.job={'state':'idle'}
 def get(self,path):
  with urllib.request.urlopen('https://huggingface.co/api/models'+path,timeout=20) as response:return json.load(response)
 def search(self,query):
  if not isinstance(query,str) or not 1<=len(query.strip())<=120:raise ModelError('Enter a model search of 1 to 120 characters.',400)
  try:models=self.get('?'+urllib.parse.urlencode({'search':query.strip(),'limit':12,'filter':'gguf'}))
  except (OSError,ValueError):raise ModelError('Hugging Face search is unavailable.',502) from None
  return [{'repo':m['id'],'downloads':m.get('downloads',0)} for m in models]
 def files(self,repo):
  if not isinstance(repo,str) or not REPO.fullmatch(repo) or '..' in repo:raise ModelError('Choose a valid Hugging Face repository.',400)
  try:m=self.get('/'+repo+'?blobs=true')
  except (OSError,ValueError):raise ModelError('Could not read this Hugging Face repository.',502) from None
  files=[]
  for f in m.get('siblings',[]):
   name=f['rfilename'];size=f.get('size',0);checksum=f.get('lfs',{}).get('sha256','')
   if any(part in name.lower() for part in ['imatrix','mmproj']) or re.search(r'-\d{5}-of-\d{5}\.gguf$',name):continue
   if name.endswith('.gguf') and '..' not in name and 0<size<=MAX_BYTES and re.fullmatch('[a-f0-9]{64}',checksum):
    files.append({'filename':name,'bytes':size,'sha256':checksum})
  return {'repo':repo,'revision':m['sha'],'files':files}
 def start(self,repo,filename):
  metadata=self.files(repo)
  matches=[f for f in metadata['files'] if f['filename']==filename]
  if not matches:raise ModelError('Choose a listed GGUF file no larger than 3 GB.',400)
  file=matches[0]
  self.state.mkdir(parents=True,exist_ok=True)
  if shutil.disk_usage(self.state).free<file['bytes']+512*1024**2:raise ModelError('Not enough disk space for this download.',409)
  with self.lock:
   if self.job['state']=='downloading':raise ModelError('A download is already running.',409)
   registry=self.state/'downloaded-models.json'
   entries=json.loads(registry.read_text()) if registry.exists() else {}
   for label,entry in entries.items():
    cached=self.state/'models'/entry['file']
    if entry.get('sha256')==file['sha256'] and cached.is_file() and cached.stat().st_size==file['bytes']:
     self.job={'state':'complete','model':'Model '+label}
     return dict(self.job)
   self.job={'state':'downloading','repo':repo,'received_bytes':0,'total_bytes':file['bytes']}
   threading.Thread(target=self.download,args=(metadata,file),daemon=True).start()
  return dict(self.job)
 def download(self,metadata,file):
  folder=self.state/'models'
  filename=file['sha256']+'.gguf';partial=folder/(filename+'.partial')
  try:
   folder.mkdir(exist_ok=True,mode=0o700)
   url='https://huggingface.co/'+metadata['repo']+'/resolve/'+metadata['revision']+'/'+urllib.parse.quote(file['filename'],safe='/')
   digest=hashlib.sha256();received=0;magic=b''
   with urllib.request.urlopen(url,timeout=60) as response,partial.open('wb') as target:
    while True:
     chunk=response.read(1024*1024)
     if not chunk:break
     if not received:magic=chunk[:4]
     received+=len(chunk)
     if received>file['bytes']:raise ValueError('Size mismatch')
     digest.update(chunk);target.write(chunk)
     with self.lock:self.job['received_bytes']=received
   if received!=file['bytes'] or digest.hexdigest()!=file['sha256'] or magic!=b'GGUF':raise ValueError('Verification failed')
   partial.replace(folder/filename)
   registry=self.state/'downloaded-models.json'
   entries=json.loads(registry.read_text()) if registry.exists() else {}
   available=[chr(c) for c in range(ord('F'),ord('Z')+1) if chr(c) not in entries]
   if not available:raise ValueError('Catalog is full')
   label=available[0]
   entries[label]={'name':metadata['repo'],'capability':'GGUF chat; runtime compatibility required','file':filename,'revision':metadata['revision'],'sha256':file['sha256']}
   temporary=registry.with_suffix('.tmp');temporary.write_text(json.dumps(entries));temporary.chmod(0o600);temporary.replace(registry)
   with self.lock:self.job.update(state='complete',model='Model '+label)
  except (OSError,ValueError,KeyError):
   partial.unlink(missing_ok=True)
   with self.lock:self.job.update(state='error',error='Download or verification failed. No model was selected or loaded.')
 def status(self):
  with self.lock:return dict(self.job)

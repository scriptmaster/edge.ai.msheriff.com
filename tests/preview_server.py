"""Local browser QA, with a fake OTP sender and fake HF download service."""
import atexit
import os
import secrets
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import create_app
from catalog import Catalog
import uvicorn
root=Path(__file__).resolve().parents[1]
folder=Path('/tmp/edge-browser-qa');folder.mkdir(exist_ok=True,mode=0o700)
os.environ['EDGE_STATE_DIR']=str(folder)
def sender(code,config):
 path=folder/'otp';fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
 with os.fdopen(fd,'w') as out:out.write(code)
model=Catalog(root/'.runtime/llama-server',root/'.runtime/SmolLM2-135M-Instruct-Q8_0.gguf',port=5517)
app=create_app({'PUBLIC_ORIGIN':'http://localhost:5516','EDGE_AUTH_SECRET':secrets.token_urlsafe(48),'AUTH_DB':str(folder/'auth.sqlite')},controller=model,sender=sender)
hf=app.state.services['edge_hf']
hf.search=lambda query:[{'repo':'qa/gguf-model','downloads':1}]
hf.files=lambda repo:{'repo':repo,'revision':'a'*40,'files':[{'filename':'qa.gguf','bytes':8,'sha256':'b'*64}]}
def download(repo,filename):
 import json
 (folder/'downloaded-models.json').write_text(json.dumps({'F':{'name':repo,'capability':'QA fixture','file':'qa.gguf'}}))
 hf.job={'state':'complete','model':'Model F'}
 return hf.job
hf.start=download
atexit.register(model.unload)
uvicorn.run(app,host='127.0.0.1',port=5516,workers=1,access_log=False,proxy_headers=False)

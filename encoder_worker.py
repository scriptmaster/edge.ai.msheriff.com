import json,os
from http.server import BaseHTTPRequestHandler,HTTPServer
import torch
from transformers import AutoTokenizer,AutoModel

torch.set_num_threads(2)
path=os.environ['EDGE_ENCODER_PATH']
tokenizer=AutoTokenizer.from_pretrained(path,local_files_only=True)
model=AutoModel.from_pretrained(path,local_files_only=True).eval()
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def send(self,data):
  raw=json.dumps(data).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
 def do_GET(self):self.send({'status':'ok'})
 def do_POST(self):
  data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  inputs=tokenizer(data['text'],return_tensors='pt',truncation=True,max_length=512)
  with torch.inference_mode(): hidden=model(**inputs).last_hidden_state
  vector=hidden.mean(dim=1)[0].tolist()
  self.send({'paragraphs':['Model A encoded your text into numerical features. It does not generate conversational answers.'],'encoding':{'shape':list(hidden.shape),'pooled_features':vector}})
HTTPServer(('127.0.0.1',int(os.environ.get('EDGE_MODEL_PORT','5515'))),Handler).serve_forever()

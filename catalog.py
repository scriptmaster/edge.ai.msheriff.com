"""One shared active model; names are exposed only through the admin catalog."""
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError
from model import (
 ModelController, ModelError, arithmetic_answer, is_current_time_question,
)
from speeds import ModelSpeeds

BUILTINS = {
 'A': {'name':'knowledgator/EdgeCoder-31M','capability':'Text encoding / JSON features','worker':'encoder_worker.py','folder':'encoder'},
 'B': {'name':'HuggingFaceTB/SmolLM2-135M-Instruct','capability':'Chat generation'},
 'C': {'name':'microsoft/deberta-base','capability':'Masked-word prediction with [MASK]','worker':'masked_worker.py','folder':'deberta-base'},
 'D': {'name':'LiquidAI/LFM2.5-1.2B-Instruct','capability':'Chat generation; dense Q4_K_M','file':'LFM2.5-1.2B-Instruct-Q4_K_M.gguf'},
 'E': {'name':'LiquidAI/LFM2-8B-A1B','capability':'Chat generation; MoE IQ2_M','file':'LiquidAI_LFM2-8B-A1B-IQ2_M.gguf'},
}

class Catalog(ModelController):
 def __init__(self,binary,model_path,port=5515):
  super().__init__(binary,model_path,port)
  self.base_binary=Path(binary);self.base_model=Path(model_path)
  self.state_dir=Path(os.environ.get('EDGE_STATE_DIR','/var/lib/edge-ai'))
  self.selected='B'
  self.speeds=ModelSpeeds(self.state_dir/'model-speeds.sqlite')
 def entries(self):
  entries={k:dict(v) for k,v in BUILTINS.items()}
  registry=self.state_dir/'downloaded-models.json'
  if registry.exists():entries.update(json.loads(registry.read_text()))
  return entries
 def spec(self):return self.entries()[self.selected]
 def catalog(self):
  speeds=self.speeds.snapshot()
  return [{'id':k,**{f:v[f] for f in ['name','capability']},'speed':speeds.get(k)} for k,v in self.entries().items()]
 def select(self,value):
  with self.lock:
   if not isinstance(value,str) or value not in self.entries():raise ModelError('Choose an available model.',400)
   if self.status()['state'] not in ['unloaded','error']:raise ModelError('Unload the current model before switching.',409)
   self.selected=value
   spec=self.spec()
   self.binary=self.base_binary if value in ['A','B','C'] else self.state_dir/'runtime/liquid/llama-server'
   self.model_path=self.base_model if value in ['A','B','C'] else self.state_dir/'models'/spec['file']
   return self.status()
 def status(self):
  result=super().status();result['model']='Model '+self.selected
  spec=self.spec()
  if 'worker' in spec:result['model_file_bytes']=sum(p.stat().st_size for p in (self.state_dir/spec['folder']).glob('*.safetensors'))
  return result
 def runtime_ready(self):
  if 'worker' not in self.spec():return super().runtime_ready()
  return (Path(__file__).resolve().parent/'.encoder-venv/bin/python').exists() and (self.state_dir/self.spec()['folder']/'config.json').exists()
 def command(self):
  spec=self.spec()
  if 'worker' not in spec:return super().command()
  root=Path(__file__).resolve().parent
  return [str(root/'.encoder-venv/bin/python'),str(root/spec['worker'])]
 def load(self):
  # The base controller creates a credentials-free process environment.
  with self.lock:
   if self.status()['state'] in ['loaded','loading']:return self.status()
   spec=self.spec()
   if 'worker' in spec:os.environ['EDGE_ENCODER_PATH']=str(self.state_dir/spec['folder'])
   if self.selected not in ['A','B','C']:
    from model import system_memory
    needed=self.model_path.stat().st_size + 256*1024**2 if self.model_path.is_file() else 0
    if needed>system_memory()['system_available_bytes']:raise ModelError('Not enough available RAM to load this model safely.',409)
   return super().load()
 def reply(self,messages):
  choice=self.selected
  start=time.monotonic()
  result=self._reply(messages)
  elapsed=time.monotonic()-start
  server_answer=choice not in ['A','C'] and (
   arithmetic_answer(messages[-1]['content']) is not None
   or is_current_time_question(messages[-1]['content'])
  )
  if not server_answer:self.speeds.record(choice,elapsed)
  return result
 def _reply(self,messages):
  if self.selected=='B':return super().reply(messages)
  if 'worker' not in self.spec():return self.templated_reply(messages)
  if not self.generation.acquire(blocking=False):raise ModelError('Model is busy.',429)
  try:
   with self.lock:
    if self.status()['state']!='loaded':raise ModelError('An admin must load the model first.')
    process=self.process;choice=self.selected
   text=messages[-1]['content']
   if choice=='C' and '[MASK]' not in text and '<mask>' not in text:raise ModelError('Include [MASK] to predict a missing word.',400)
   try:result=self.request('/complete' if choice=='C' else '/encode',{'text':text},timeout=60)
   except HTTPError as e:raise ModelError('Keep 1 to 8 [MASK] tokens within the first 512 tokens.',400 if e.code==400 else 502) from None
   except (OSError,ValueError):raise ModelError('Model inference failed.',502) from None
   with self.lock:
    if self.process is not process:raise ModelError('Model was unloaded.')
   return result
  finally:self.generation.release()

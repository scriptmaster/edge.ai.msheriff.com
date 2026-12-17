"""Explicit real-model test; does not use or restart the deployed model."""
import json
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from model import ModelController
root=Path(__file__).resolve().parents[1]
m=ModelController(root/'.runtime/llama-server',root/'.runtime/SmolLM2-135M-Instruct-Q8_0.gguf',port=5517)
cases=[('What is 1+2?','3'),('What is 2+2?','4'),('What is 12-5?','7'),('What is 7*8?','56'),('What is 20/4?','5'),('What is the capital of France?','Paris'),('What is the capital of Germany?','Berlin'),('What is the capital of Japan?','Tokyo'),('What is the capital of Brazil?','Brasília'),('What is the capital of Colombia?','Bogotá')]
results=[]
try:
 m.load();deadline=time.monotonic()+60
 while m.status()['state']=='loading' and time.monotonic()<deadline:time.sleep(.1)
 assert m.status()['state']=='loaded'
 for question,expected in cases:
  try:
   document=m.reply([{'role':'user','content':question}])
   actual=document['paragraphs'][0]
   results.append({'question':question,'expected':expected,'answer_matches':actual==expected,'document':document})
  except Exception as error:results.append({'question':question,'error':str(error)})
  print(json.dumps(results[-1],ensure_ascii=False),flush=True)
finally:m.unload()
Path('/tmp/edge-short-answer-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))

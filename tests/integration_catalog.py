"""Explicit, bounded-model trials using isolated local ports."""
import json,os,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from catalog import Catalog
from model import arithmetic_answer
root=Path(__file__).resolve().parents[1]
os.environ['EDGE_STATE_DIR']=str(root/'.runtime/test-state')
choice=sys.argv[1] if len(sys.argv)>1 else 'D'
m=Catalog(root/'.runtime/llama-server',root/'.runtime/SmolLM2-135M-Instruct-Q8_0.gguf',port=5517)
results=[]
try:
 m.select(choice);start=time.monotonic();m.load();deadline=time.monotonic()+60
 while m.status()['state']=='loading' and time.monotonic()<deadline:time.sleep(.2)
 assert m.status()['state']=='loaded',m.status()
 print(json.dumps({'model':choice,'loaded':m.status(),'load_seconds':time.monotonic()-start}),flush=True)
 if choice=='A':cases=[('Testing the original encoder.',None)]
 elif choice=='C':cases=[('The capital of France is [MASK].','Paris'),('The opposite of hot is [MASK].','cold')]
 else:cases=[('What is 1+2?','3'),('What is 2+2?','4'),('What is 12-5?','7'),('What is 7*8?','56'),('What is 20/4?','5'),('What is the capital of France?','Paris'),('What is the capital of Germany?','Berlin'),('What is the capital of Japan?','Tokyo'),('What is the capital of Brazil?','Brasília'),('What is the capital of Colombia?','Bogotá')]
 for question,expected in cases:
  start=time.monotonic()
  try:
   doc=m.reply([{'role':'user','content':question}])
   actual=doc['paragraphs'][0]
   match=None if expected is None else actual.strip().rstrip('.!?')==expected
   results.append({'model':choice,'question':question,'expected':expected,'answer_matches':match,'arithmetic_verified_by_server':arithmetic_answer(question) is not None,'seconds':time.monotonic()-start,'document':doc})
  except Exception as error:results.append({'model':choice,'question':question,'error':str(error),'seconds':time.monotonic()-start})
  print(json.dumps(results[-1],ensure_ascii=False),flush=True)
 print(json.dumps({'model':choice,'after_reply':m.status()}),flush=True)
finally:
 print(json.dumps({'model':choice,'unloaded':m.unload()}),flush=True)
 (root/f'docs/model-{choice.lower()}-test.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')

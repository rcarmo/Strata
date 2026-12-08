#!/usr/bin/env python3
import json,os,pathlib,sys
repo=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(repo/'terminal/tools'))
from strata_tokenizer import Tokenizer
root=pathlib.Path(os.environ['STRATA_QWEN4_RUN']);cfg=json.loads(pathlib.Path('/home/agent/.config/strata/qwen4.json').read_text());model=pathlib.Path(cfg['args'][cfg['args'].index('--native')+1]);t=Tokenizer.from_gguf(model)
def render(s):return '<|im_start|>system\nReasoning effort is set to off.<|im_end|>\n<|im_start|>user\n'+s+'<|im_end|>\n<|im_start|>assistant\n<think></think>'
checks=[]
for name,s,n in [('arithmetic','Return only the integer result of 23 multiplied by 17.',64),('json','Return only a JSON object with key primes and value the first five prime numbers.',96),('code','Write a Python function square(x) returning x*x. Return only the function, no explanation.',128)]:
 p=render(s);checks.append({'name':name,'prompt':p,'tokens':t.encode(p,parse_special=True),'max_new':n})
(root/'fixtures.json').write_text(json.dumps(checks))
fixtures=[]
for target in[8192,32768]:
 n=(target-600)//40;inserts={n//10:('ROSE',184625),n//2:('ORCHID',739241),9*n//10:('CEDAR',685130)};rows=[]
 for i in range(n):
  rows.append(f'Ledger row {i}: Component graphite records ownership notes. Each batch validates bounds, preserves cancellation, and releases temporary workspace after the analysis has finished.')
  if i in inserts:
   name,code=inserts[i];rows.append(f'The unique project {name} has inventory reference number {code}.')
 before='Read this operational ledger carefully.\n'+'\n'.join(rows)+'\nSupplementary neutral status:'
 after='\nFirst list the six-digit inventory reference number next to each project name ROSE, ORCHID and CEDAR. Then write at least 1800 words explaining a practical ownership, cancellation and memory-accounting design. Continue with detailed worked examples and Python pseudocode.'
 padding=target-len(t.encode(render(before+after),parse_special=True));assert padding>=0
 for _ in range(8):
  p=render(before+' pending'*padding+after);ids=t.encode(p,parse_special=True)
  if len(ids)==target:break
  padding+=target-len(ids);assert padding>=0
 else:raise AssertionError('Exact shared input construction')
 fixtures.append({'name':f'context-{target}','prompt':p,'tokens':ids,'max_new':512,'expected':{'ROSE':184625,'ORCHID':739241,'CEDAR':685130}})
 print('Shared MTP on/off input:',len(ids),'tokens')
p=render('Write a detailed Python implementation of a thread-safe bounded LRU cache with get and put, including tests and an explanation of the concurrency design. Continue with concrete examples.')
fixtures.insert(0,{'name':'warmup','prompt':p,'tokens':t.encode(p,parse_special=True),'max_new':128});(root/'comparison-fixtures.json').write_text(json.dumps(fixtures));(root/'baseline-config.json').write_text(json.dumps(cfg,indent=2))

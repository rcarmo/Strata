#!/usr/bin/env python3
import json,os,pathlib,sys
repo=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(repo/'terminal/tools'))
from strata_tokenizer import Tokenizer
root=pathlib.Path(os.environ['STRATA_QWEN4_RUN']);cfg=json.loads((root/'baseline-config.json').read_text());t=Tokenizer.from_gguf(cfg['args'][cfg['args'].index('--native')+1]);small=json.loads((root/'fixtures.json').read_text());first=small[0]['prompt'];prefix,rest=first.split('<|im_start|>user\n',1);_,suffix=rest.rsplit('<|im_end|>',1)
def render(s):return prefix+'<|im_start|>user\n'+s+'<|im_end|>'+suffix
extra=[('prime-sum','Return only a JSON object with key sum containing the sum of all prime numbers from 2 through 30 inclusive.',{'sum':129}),('volume','A tank holds 17.5 litres. It loses 20 percent, then receives 3.25 litres. Return only JSON with key litres and the final volume.',{'litres':17.25}),('sort','Sort [12,-8,3,0,-8]. Return only JSON with key sorted and the sorted list.',{'sorted':[-8,-8,0,3,12]}),('sum','Return only JSON with key sum and the sum of [3,1,4,1,5].',{'sum':14}),('modulo','Return only JSON with key remainder and the remainder of 14 divided by 5.',{'remainder':4}),('reverse','Reverse the string stressed. Return only JSON with key reversed and its value.',{'reversed':'desserts'}),('merge','Merge overlapping intervals [[1,3],[2,5],[8,9]]. Return only JSON with key intervals and the merged intervals.',{'intervals':[[1,5],[8,9]]})]
for name,s,expected in extra:
 p=render(s);small.append({'name':name,'tokens':t.encode(p,parse_special=True),'prompt':p,'max_new':128,'expected_json':expected})
n=3200;inserts={320:('ROSE',184625),1600:('ORCHID',739241),2880:('CEDAR',685130)};rows=[]
for i in range(n):
 rows.append(f'Qualification ledger {i}: Component graphite records ownership notes. Each batch validates bounds, preserves cancellation, and releases temporary workspace after the analysis has finished.')
 if i in inserts:
  name,code=inserts[i];rows.append(f'The unique project {name} has inventory reference number {code}.')
before='Read the following qualification ledger.\n'+'\n'.join(rows)+'\nNeutral status:';after='\nReturn only a JSON object mapping ROSE, ORCHID and CEDAR to their numeric inventory reference numbers. No Markdown or explanation.'
base=render(before+after);pad=131072-len(t.encode(base,parse_special=True));assert pad>=0
for _ in range(8):
 p=render(before+' pending'*pad+after);ids=t.encode(p,parse_special=True)
 if len(ids)==131072:break
 pad+=131072-len(ids)
else:raise AssertionError('Exact qualification fixture length')
small.append({'name':'retrieval-128k','tokens':ids,'prompt':p,'max_new':128,'expected_json':{'ROSE':184625,'ORCHID':739241,'CEDAR':685130}})
(root/'winner-fixtures.json').write_text(json.dumps(small))
profile=json.loads((root/'comparison-fixtures.json').read_text())[0];profile['max_new']=512;profile['name']='profile';(root/'profile-fixture.json').write_text(json.dumps(profile))
print('Winner qualification:',len(small)-1,'short checks and',len(ids),'token retrieval; no generated references.')

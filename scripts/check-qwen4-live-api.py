#!/usr/bin/env python3
"""Qualify the running production Strata service through its public LAN API. Read-only: never stops or restarts it."""
import datetime,json,os,pathlib,re,subprocess,threading,time,urllib.request
ROOT=pathlib.Path(os.environ['STRATA_QWEN4_RUN']);OUT=ROOT/'live-api';BASE='http://192.168.1.208:8112';SAFE=True;STOP=threading.Event();ABORT=[]
def post(path,body,timeout=600):
 req=urllib.request.Request(BASE+path,json.dumps(body).encode(),{'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=timeout)as r:return json.load(r)
def monitor(since):
 # Observation only: this script does not own the service, so a guard breach is reported, not acted on.
 global SAFE
 with(OUT/'telemetry.jsonl').open('x')as f:
  i=0
  while not STOP.is_set():
   row={'at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
   try:
    s=subprocess.check_output(['nvidia-smi','--query-gpu=temperature.gpu,memory.used,memory.total,utilization.gpu,power.draw,clocks.sm','--format=csv,noheader,nounits'],text=True,timeout=10).strip();row['gpu']=s;g=[float(x)for x in s.split(',')]
    if g[0]>=72 or g[2]-g[1]<960:raise RuntimeError('Temperature/free-VRAM guard')
    if i%5==0:
     p=subprocess.run(['sudo','-n','journalctl','-k','--since',since,'--quiet','--no-pager','-o','cat','-g','NVRM: Xid|GPU has fallen off'],capture_output=True,text=True,timeout=10)
     if p.returncode not in[0,1]or p.stderr or p.stdout.strip():raise RuntimeError('GPU fault/observation: '+p.stdout+p.stderr)
    i+=1;f.write(json.dumps(row)+'\n');f.flush()
   except Exception as e:
    SAFE=False;ABORT.append(str(e));row['abort']=str(e);f.write(json.dumps(row)+'\n');f.flush();return
   STOP.wait(1)
def guard():
 if not SAFE:raise RuntimeError('Safety guard tripped: '+'; '.join(ABORT))
def chat(s,**kw):
 guard();r=post('/v1/chat/completions',{'model':'qwen4-35b-a3b','messages':[{'role':'user','content':s}],'temperature':0,'max_tokens':128,'reasoning_effort':'off','chat_template_kwargs':{'enable_thinking':False},**kw});guard();return r
def strip(s):
 s=s.strip()
 if s.startswith('```'):s=s.split('\n',1)[1].rsplit('```',1)[0].strip()
 return s
def semantic(c,text):
 """Semantic gates, as in profile-qwen4-upgrade.py; no generated-text equality beyond exact small answers."""
 if 'expected_json'in c:
  try:return json.loads(strip(text))==c['expected_json']
  except ValueError:return False
 if c['name']=='arithmetic':return text.strip()=='391'
 if c['name']=='json':
  try:return json.loads(strip(text))=={'primes':[2,3,5,7,11]}
  except ValueError:return False
 if c['name']=='code':
  import ast
  try:
   fn=next(n for n in ast.parse(strip(text)).body if isinstance(n,ast.FunctionDef));r=next(n for n in fn.body if isinstance(n,ast.Return))
   return fn.name=='square'and[a.arg for a in fn.args.args]==['x']and isinstance(r.value,ast.BinOp)and isinstance(r.value.op,ast.Mult)and all(isinstance(n,ast.Name)and n.id=='x'for n in[r.value.left,r.value.right])
  except(SyntaxError,StopIteration):return False
 raise ValueError(c['name'])
def main():
 if OUT.exists():raise RuntimeError('Existing live API validation: inspect before retry')
 OUT.mkdir(mode=0o700)
 with urllib.request.urlopen(BASE+'/metrics',timeout=5)as r:m=json.load(r)
 assert m['live']['state']=='idle'and m['live']['queued']==0,m['live']
 assert m['engine']['drafting']==os.environ.get('QWEN4_DRAFTING','dflash2') and m['engine']['context']==262144,m['engine']
 mon=threading.Thread(target=monitor,args=(datetime.datetime.now(datetime.timezone.utc).isoformat(),));mon.start()
 try:
  with urllib.request.urlopen(BASE+'/props',timeout=5)as r:assert json.load(r)['default_generation_settings']['n_ctx']==262144
  with urllib.request.urlopen(BASE+'/',timeout=5)as r:assert r.status==200 and len(r.read())>1000
  r=chat('Return only the integer result of 23 multiplied by 17.');assert r['choices'][0]['message']['content'].strip()=='391',r
  print('Health, UI HTML, 262144 context, alias and arithmetic passed.',flush=True)
  fx=json.loads((ROOT/'winner-fixtures.json').read_text());short=[c for c in fx if c['name']!='retrieval-128k'];ok=0
  for c in short:
   user=c['prompt'].split('<|im_start|>user\n',1)[1].rsplit('<|im_end|>',1)[0];r=chat(user,max_tokens=c['max_new'],strata_checkpoint=False)
   passed=semantic(c,r['choices'][0]['message']['content'])
   ok+=passed;assert passed or c['name']=='volume',(c['name'],r['choices'][0]['message']['content'])  # volume: known near-tie, ~50% on 0.1.75.1 and 0.1.77
  print(f'{ok}/{len(short)} independent short JSON checks passed.',flush=True)
  tool={'type':'function','function':{'name':'get_weather','description':'Get weather for a city','parameters':{'type':'object','properties':{'city':{'type':'string'}},'required':['city']}}}
  r=chat('Use get_weather to get weather for Lisbon. Do not guess.',tools=[tool],tool_choice={'type':'function','function':{'name':'get_weather'}})
  calls=r['choices'][0]['message'].get('tool_calls');assert calls and calls[0]['function']['name']=='get_weather'and json.loads(calls[0]['function']['arguments'])['city'].lower()=='lisbon',r
  print('OpenAI function-call parsing passed.',flush=True)
  body={'model':'qwen4-35b-a3b','messages':[{'role':'user','content':'Return only the integer result of 23 multiplied by 17.'}],'temperature':0,'max_tokens':32,'stream':True,'reasoning_effort':'off','chat_template_kwargs':{'enable_thinking':False}};text=''
  with urllib.request.urlopen(urllib.request.Request(BASE+'/v1/chat/completions',json.dumps(body).encode(),{'Content-Type':'application/json'}),timeout=60)as r:
   for line in r:
    s=line.decode().strip()
    if s=='data: [DONE]':break
    if s.startswith('data: '):text+=(json.loads(s[6:]).get('choices')or[{}])[0].get('delta',{}).get('content')or''
  assert text.strip()=='391',text;print('OpenAI SSE streaming passed.',flush=True)
  case=next(c for c in json.loads((ROOT/'comparison-fixtures.json').read_text()) if c['name']=='context-32768');user=case['prompt'].split('<|im_start|>user\n',1)[1].rsplit('<|im_end|>',1)[0];t=time.monotonic()
  r=chat(user,max_tokens=512,logit_bias={'248046':-100,'248044':-100},strata_checkpoint=False);s=r['choices'][0]['message']['content']
  assert all((x:=re.search(k+r'\D{0,48}([0-9]{6})(?![0-9])',s,re.I))and int(x.group(1))==v for k,v in case['expected'].items()),s[:800]
  assert r['usage']['completion_tokens']==512 and r.get('timings',{}).get('draft_n',0)>0 and r['timings'].get('draft_n_accepted',0)>0,(r['usage'],r.get('timings'))
  summary={'load_usage':r['usage'],'load_wall_s':time.monotonic()-t,'load_timings':r.get('timings')};print('32768-token load:',json.dumps(summary),flush=True)
  long=[c for c in fx if c['name']=='retrieval-128k'][0];user=long['prompt'].split('<|im_start|>user\n',1)[1].rsplit('<|im_end|>',1)[0];t=time.monotonic()
  r=chat(user,max_tokens=128,strata_checkpoint=False);text=strip(r['choices'][0]['message']['content'])
  assert json.loads(text)==long['expected_json'],text;assert r['usage']['prompt_tokens']==131072,r['usage']
  summary.update(passed=True,short_checks=ok,tool_call=True,sse=True,long_usage=r['usage'],long_wall_s=time.monotonic()-t,long_timings=r.get('timings'),safety=SAFE)
  (OUT/'summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary),flush=True)
 finally:
  STOP.set();mon.join(timeout=20)
try:main()
except BaseException as e:
 if OUT.exists():(OUT/'failed.json').write_text(json.dumps({'error':str(e),'success':False}))
 print('Live API qualification stopped:',e,flush=True);raise

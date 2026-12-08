#!/usr/bin/env python3
"""Two concurrent chat sessions against a private server on 127.0.0.1:8119 started from a temp config (parallel N).
Production is stopped at an idle boundary and restarted at the end. Guards: 72 C, <960 MiB free VRAM, Xid. Usage: two-session-qwen4.py <parallel> <out-name>"""
import concurrent.futures as cf,datetime,json,os,pathlib,re,subprocess,sys,threading,time,urllib.request
ROOT=pathlib.Path(os.environ['STRATA_QWEN4_RUN']);PAR=int(sys.argv[1]);OUT=ROOT/sys.argv[2];OUT.mkdir(mode=0o700)
SVC=pathlib.Path('/home/agent/.local/lib/strata/qwen4-service-0.1.77');B='http://127.0.0.1:8119';STOP=threading.Event();ST={'T':0,'free':1e9,'W':0,'abort':None}
since=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
def mon(pid):
 i=0
 while not STOP.is_set():
  try:
   x=[float(v) for v in subprocess.check_output(['nvidia-smi','--query-gpu=temperature.gpu,memory.free,power.draw','--format=csv,noheader,nounits'],text=True,timeout=10).split(',')]
   ST['T']=max(ST['T'],x[0]);ST['free']=min(ST['free'],x[1]);ST['W']=max(ST['W'],x[2])
   bad=x[0]>=72 or x[1]<960
   if i%5==0:
    p=subprocess.run(['sudo','-n','journalctl','-k','--since',since,'-q','--no-pager','-o','cat','-g','NVRM: Xid|GPU has fallen off'],capture_output=True,text=True,timeout=10);bad=bad or bool(p.stdout.strip())
   if bad:ST['abort']=x;os.killpg(pid,15);STOP.set();return
  except Exception as e:ST['abort']=str(e);os.killpg(pid,15);STOP.set();return
  i+=1;time.sleep(1)
def chat(msgs,n,**kw):
 r=urllib.request.Request(B+'/v1/chat/completions',json.dumps({'model':'qwen4-35b-a3b','messages':msgs,'temperature':0,'max_tokens':n,'reasoning_effort':'off','chat_template_kwargs':{'enable_thinking':False},**kw}).encode(),{'Content-Type':'application/json'})
 t=time.monotonic()
 with urllib.request.urlopen(r,timeout=900)as f:z=json.load(f)
 return z,time.monotonic()-t
fx=json.loads((ROOT/'comparison-fixtures.json').read_text());usr=lambda c:c['prompt'].split('<|im_start|>user\n',1)[1].rsplit('<|im_end|>',1)[0]
F={c['name']:c for c in fx}
def gate(c,text):
 if 'must' in c:return all(x in text for x in c['must']) and not any(x in text for x in c['must_not'])
 return all((m:=re.search(k+r'\D{0,48}([0-9]{6})(?![0-9])',text,re.I)) and int(m.group(1))==v for k,v in c['expected'].items())
def session(sid,names,start):
 rows=[];hist=[]
 time.sleep(start)
 for name in names:
  c=F[name];z,wall=chat([{'role':'user','content':usr(c)+f'\n(session {sid})'}],512,logit_bias={'248046':-100,'248044':-100},strata_checkpoint=False)
  t=z.get('timings',{});text=z['choices'][0]['message']['content']
  rows.append({'sid':sid,'case':name,'wall_s':round(wall,2),'out':z['usage']['completion_tokens'],'prompt':z['usage']['prompt_tokens'],'decode_tps':t.get('predicted_per_second'),'prefill_tps':t.get('prompt_per_second'),'draft':[t.get('draft_n_accepted'),t.get('draft_n')],'pass':gate(c,text)})
  print(json.dumps(rows[-1]),flush=True)
 # follow-up turn reusing the session's own history (cache isolation between sessions)
 c=F[names[0]];hist=[{'role':'user','content':usr(c)+f'\n(session {sid})'},{'role':'assistant','content':'Noted.'},{'role':'user','content':'Reply with the single word OK.'}]
 z,wall=chat(hist,8);rows.append({'sid':sid,'case':'follow-up','wall_s':round(wall,2),'cached':z['usage'].get('prompt_tokens_details',{}).get('cached_tokens'),'prompt':z['usage']['prompt_tokens'],'answer':z['choices'][0]['message']['content'][:20]})
 print(json.dumps(rows[-1]),flush=True);return rows
cfg=json.load(open('/home/agent/.config/strata/qwen4.json'));cfg['parallel']=PAR;a=cfg['args'];i=a.index('--conversation-spill-dir');a[i+1]=str(OUT/'spill');(OUT/'spill').mkdir()
(OUT/'config.json').write_text(json.dumps(cfg));(OUT/'config.json').chmod(0o600)
with urllib.request.urlopen('http://192.168.1.208:8112/metrics',timeout=5)as r:live=json.load(r)['live']
assert live['state']=='idle' and live['queued']==0,live
subprocess.run(['systemctl','--user','stop','strata-qwen4'],check=True,timeout=90)
env={k:v for k,v in os.environ.items() if k not in('LD_PRELOAD','LD_LIBRARY_PATH','PYTHONHOME')};env.update(PYTHONPATH=str(SVC/'terminal'),PYTHONNOUSERSITE='1',STRATA_DATA_DIR=str(OUT/'data'))
P=subprocess.Popen([str(SVC/'python/bin/python'),'-Bs',str(SVC/'terminal/serve/server.py'),'--engine','strata','--config',str(OUT/'config.json'),'--host','127.0.0.1','--port','8119','--no-api-key','--offline','--strict-model'],stdout=open(OUT/'server.log','w'),stderr=subprocess.STDOUT,env=env,start_new_session=True)
threading.Thread(target=mon,args=(P.pid,),daemon=True).start()
try:
 for _ in range(240):
  try:
   with urllib.request.urlopen(B+'/health',timeout=2)as r:
    if json.load(r).get('status')=='ok':break
  except OSError:pass
  if P.poll() is not None or STOP.is_set():raise SystemExit('server failed: '+str(ST))
  time.sleep(1)
 with urllib.request.urlopen(B+'/metrics',timeout=5)as r:eng=json.load(r)['engine']
 print('engine',{k:eng.get(k) for k in('version','drafting','expert_slots','vram_free_mib','kv_resident','batch','slots')},flush=True)
 chat([{'role':'user','content':'Return only the integer result of 23 multiplied by 17.'}],16)
 res={}
 for mode in ('solo','pair'):
  t=time.monotonic()
  if mode=='solo':rows=session('A',['code-edit','code-gen','context-8192'],0)
  else:
   with cf.ThreadPoolExecutor(2)as ex:
    fa=ex.submit(session,'A',['code-edit','code-gen','context-8192'],0);fb=ex.submit(session,'B',['code-gen','context-8192','code-edit'],0.5);rows=fa.result()+fb.result()
  res[mode]={'rows':rows,'wall_s':round(time.monotonic()-t,1),'tokens':sum(r.get('out',0) for r in rows if r['case']!='follow-up')}
  print(mode,'aggregate',round(res[mode]['tokens']/res[mode]['wall_s'],1),'tok/s over',res[mode]['wall_s'],'s',flush=True)
 (OUT/'summary.json').write_text(json.dumps({'parallel':PAR,'engine':eng,'res':res,'safety':ST},indent=1))
 print('safety',ST)
finally:
 STOP.set()
 try:os.killpg(P.pid,15);P.wait(60)
 except Exception:
  try:os.killpg(P.pid,9)
  except Exception:pass
 subprocess.run(['systemctl','--user','start','strata-qwen4'],check=True,timeout=90)
 for _ in range(120):
  try:
   with urllib.request.urlopen('http://192.168.1.208:8112/health',timeout=2)as r:
    if json.load(r).get('status')=='ok':print('production restored');break
  except OSError:pass
  time.sleep(1)

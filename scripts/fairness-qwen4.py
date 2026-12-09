#!/usr/bin/env python3
"""Fairness: long prompt vs streaming chat, and chat vs chat, against a private server on 127.0.0.1:8119 started from a temp config (parallel N).
Production is stopped at an idle boundary and restarted at the end. Guards: 72 C, <960 MiB free VRAM, Xid. Usage: two-session-qwen4.py <parallel> <out-name>"""
import concurrent.futures as cf,datetime,json,os,pathlib,re,subprocess,sys,threading,time,urllib.request
ROOT=pathlib.Path(os.environ['STRATA_QWEN4_RUN']);PAR=int(sys.argv[1]);OUT=ROOT/sys.argv[2];OUT.mkdir(mode=0o700)
SVC=pathlib.Path('/home/agent/.local/lib/strata/qwen4-service-0.1.77');TERM=pathlib.Path(os.environ.get('QWEN4_TERMINAL',str(SVC/'terminal')));B='http://127.0.0.1:8119';STOP=threading.Event();ST={'T':0,'free':1e9,'W':0,'abort':None,'clk_min':1e9,'io_some_max':0,'cpu_some_max':0,'host_busy_samples':[]}
since=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
def tree_cpu(pid):
 t=0
 for p in os.listdir('/proc'):
  if not p.isdigit():continue
  try:
   f=open(f'/proc/{p}/stat').read().rsplit(')',1)[1].split()
   if int(f[2])==pid or int(p)==pid:t+=int(f[11])+int(f[12])
  except Exception:pass
 return t
LAST={}
def other_cpu(pid):
 v=[int(x) for x in open('/proc/stat').readline().split()[1:8]];tot=sum(v);busy=tot-v[3]-v[4];mine=tree_cpu(pid)
 prev=LAST.get('p');LAST['p']=(busy,mine,tot)
 if not prev or tot<=prev[2]:return None
 return round(100*(busy-prev[0]-(mine-prev[1]))/(tot-prev[2]),1)
def mon(pid):
 i=0
 while not STOP.is_set():
  try:
   x=[float(v) for v in subprocess.check_output(['nvidia-smi','--query-gpu=temperature.gpu,memory.free,power.draw,clocks.sm','--format=csv,noheader,nounits'],text=True,timeout=10).split(',')]
   ST['T']=max(ST['T'],x[0]);ST['free']=min(ST['free'],x[1]);ST['W']=max(ST['W'],x[2]);ST['clk_min']=min(ST['clk_min'],x[3]) if x[2]>40 else ST['clk_min']
   for nm in('io','cpu'):
    v=float(open(f'/proc/pressure/{nm}').read().split()[1].split('=')[1]);ST[nm+'_some_max']=max(ST[nm+'_some_max'],v)
   if i%10==0:ST['host_busy_samples'].append(other_cpu(pid))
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

def strip(t):
 t=t.strip()
 if t.startswith('```'):t=t.split('\n',1)[1].rsplit('```',1)[0].strip()
 return t
def stream(msgs,n,**kw):
 r=urllib.request.Request(B+'/v1/chat/completions',json.dumps({'model':'qwen4-35b-a3b','messages':msgs,'temperature':0,'max_tokens':n,'stream':True,'stream_options':{'include_usage':True},'reasoning_effort':'off','chat_template_kwargs':{'enable_thinking':False},**kw}).encode(),{'Content-Type':'application/json'})
 t0=time.monotonic();times=[];text='';usage={}
 with urllib.request.urlopen(r,timeout=1200)as f:
  for raw in f:
   l=raw.decode().strip()
   if l=='data: [DONE]':break
   if not l.startswith('data: '):continue
   z=json.loads(l[6:]);usage=z.get('usage')or usage
   d=((z.get('choices')or[{}])[0].get('delta')or{}).get('content')
   if d:times.append(time.monotonic());text+=d
 end=time.monotonic();gaps=[b-a for a,b in zip(times,times[1:])]
 n_out=usage.get('completion_tokens',len(times))
 return {'start':round(t0-T0,2),'ttft_s':round(times[0]-t0,2) if times else None,'total_s':round(end-t0,2),'max_gap_s':round(max(gaps),2) if gaps else None,
  'decode_tps':round((n_out-1)/(times[-1]-times[0]),1) if len(times)>1 and times[-1]>times[0] else None,'out':n_out,'prompt':usage.get('prompt_tokens')},text
usr=lambda c:c['prompt'].split('<|im_start|>user\n',1)[1].rsplit('<|im_end|>',1)[0]
F={c['name']:c for c in json.loads((ROOT/'comparison-fixtures.json').read_text())}
LONG=next(c for c in json.loads((ROOT/'winner-fixtures.json').read_text()) if c['name']=='retrieval-128k')
def gate(c,text):
 if 'must' in c:return all(x in text for x in c['must']) and not any(x in text for x in c['must_not'])
 return all((m:=re.search(k+r'\D{0,48}([0-9]{6})(?![0-9])',text,re.I)) and int(m.group(1))==v for k,v in c['expected'].items())
def long_job(tag):
 m,text=stream([{'role':'user','content':f'Run {tag}.\n'+usr(LONG)}],128,strata_checkpoint=False)
 try:ok=json.loads(strip(text))==LONG['expected_json']
 except ValueError:ok=False
 m.update(sid='A',case='retrieval-131k',tag=tag,pass_=ok);print(json.dumps(m),flush=True);return [m]
def chatter(sid,names,delay,tag):
 time.sleep(delay);rows=[]
 for i,name in enumerate(names):
  c=F[name];m,text=stream([{'role':'user','content':f'Session {sid} {tag} turn {i}.\n'+usr(c)}],256,strata_checkpoint=False)
  m.update(sid=sid,case=name,tag=tag,pass_=gate(c,text) if name!='code-gen' or True else True);rows.append(m);print(json.dumps(m),flush=True)
 return rows
cfg=json.load(open('/home/agent/.config/strata/qwen4.json'));cfg['parallel']=PAR;a=cfg['args'];i=a.index('--conversation-spill-dir');a[i+1]=str(OUT/'spill');(OUT/'spill').mkdir()
extra=json.loads(os.environ.get('QWEN4_EXTRA','{}'))
for k,v in extra.get('env',{}).items():cfg.setdefault('env',{})[k]=v
for k,v in extra.get('args',{}).items():a[a.index(k)+1]=v
(OUT/'config.json').write_text(json.dumps(cfg));(OUT/'config.json').chmod(0o600)
with urllib.request.urlopen('http://192.168.1.208:8112/metrics',timeout=5)as r:live=json.load(r)['live']
assert live['state']=='idle' and live['queued']==0,live
subprocess.run(['systemctl','--user','stop','strata-qwen4'],check=True,timeout=90)
env={k:v for k,v in os.environ.items() if k not in('LD_PRELOAD','LD_LIBRARY_PATH','PYTHONHOME')};env.update(PYTHONPATH=str(TERM),PYTHONNOUSERSITE='1',STRATA_DATA_DIR=str(OUT/'data'))
P=subprocess.Popen([str(SVC/'python/bin/python'),'-Bs',str(TERM/'serve/server.py'),'--engine','strata','--config',str(OUT/'config.json'),'--host','127.0.0.1','--port','8119','--no-api-key','--offline','--strict-model'],stdout=open(OUT/'server.log','w'),stderr=subprocess.STDOUT,env=env,start_new_session=True)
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
 T0=0
 print('engine',{k:eng.get(k) for k in('version','drafting','expert_slots','vram_free_mib','kv_resident','batch','slots')},flush=True)
 chat([{'role':'user','content':'Return only the integer result of 23 multiplied by 17.'}],16)
 res={}
 T0=time.monotonic();res['long-solo']=long_job('long-solo')
 T0=time.monotonic();res['chat-solo']=chatter('B',['code-edit','code-gen','code-edit'],0,'chat-solo')
 T0=time.monotonic()
 with cf.ThreadPoolExecutor(2)as ex:
  fa=ex.submit(long_job,'long+chat');fb=ex.submit(chatter,'B',['code-edit','code-gen','code-edit'],5,'long+chat');res['long+chat']=fa.result()+fb.result()
 T0=time.monotonic()
 with cf.ThreadPoolExecutor(2)as ex:
  fa=ex.submit(chatter,'A',['code-edit','code-gen','code-edit'],0,'chat+chat');fb=ex.submit(chatter,'B',['code-gen','code-edit','code-gen'],1,'chat+chat');res['chat+chat']=fa.result()+fb.result()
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

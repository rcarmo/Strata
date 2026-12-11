#!/usr/bin/env python3
"""Fresh-process arms from $STRATA_QWEN4_RUN/arms.json (exe, args, env, lib) in a fixed rotated order. Owns only child processes; stops/restores production."""
import datetime,hashlib,json,os,pathlib,queue,re,signal,subprocess,sys,threading,time,urllib.request
ROOT=pathlib.Path(os.environ['STRATA_QWEN4_RUN']);OUT=ROOT/os.environ.get('QWEN4_COMPARE_OUT','comparison');OWNED=False;SAFE=True;P=None;READER=None;MON=None;STOP=None;ENGINE=None;DEADLINE=0;ARM_TIMER=None;CURRENT_LABEL="";ARMS={};IDS=[];FIXFILE=os.environ.get('QWEN4_FIXTURES','comparison-fixtures.json');ARM_S=int(os.environ.get('QWEN4_ARM_S','600'))
class Halt(Exception):pass
def halt(*_):raise Halt('Comparison cancelled')
def command(a,timeout=15):return subprocess.check_output(a,text=True,timeout=timeout).strip()
def post(url,body,timeout=600):
 req=urllib.request.Request(url,json.dumps(body).encode(),{'Content-Type':'application/json'})
 with urllib.request.urlopen(req,timeout=timeout)as r:return json.load(r)
def stop_child():
 global P,MON,READER,STOP,ARM_TIMER
 if ARM_TIMER is not None:ARM_TIMER.cancel();ARM_TIMER.join(timeout=3);ARM_TIMER=None
 if STOP is not None:STOP.set()
 if P is not None and P.poll()is None:
  try:
   if ENGINE=='strata':P.stdin.write('QUIT\n');P.stdin.flush()
   else:os.killpg(P.pid,signal.SIGINT)
  except (BrokenPipeError,ProcessLookupError):pass
  try:P.wait(timeout=45)
  except subprocess.TimeoutExpired:
   os.killpg(P.pid,signal.SIGTERM)
   try:P.wait(timeout=15)
   except subprocess.TimeoutExpired:os.killpg(P.pid,signal.SIGKILL);P.wait(timeout=10)
 if MON is not None:MON.join(timeout=20);assert not MON.is_alive()
 if READER is not None:READER.join(timeout=10);assert not READER.is_alive()
 P=None;MON=None;READER=None;STOP=None

def monitor(pid,out,kind,since,stop):
 global SAFE
 floor=960 if kind=='strata'else 640
 with(out/'telemetry.jsonl').open('x')as f:
  i=0
  while not stop.is_set():
   row={'at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
   try:
    s=command(['nvidia-smi','--query-gpu=temperature.gpu,memory.used,memory.total,utilization.gpu,power.draw,clocks.sm','--format=csv,noheader,nounits']);row['gpu']=s;g=[float(x)for x in s.split(',')]
    if g[0]>=72 or g[2]-g[1]<floor:raise Halt('Temperature/free-VRAM guard')
    if i%5==0:
     p=subprocess.run(['sudo','-n','journalctl','-k','--since',since,'--quiet','--no-pager','-o','cat','-g','NVRM: Xid|GPU has fallen off'],text=True,capture_output=True,timeout=10)
     if p.returncode not in[0,1]or p.stderr or p.stdout.strip():raise Halt('GPU fault/observation: '+p.stdout+p.stderr)
    status=pathlib.Path('/proc/'+str(pid)+'/status')
    if status.exists():row['status']=status.read_text()
    i+=1;f.write(json.dumps(row)+'\n');f.flush()
   except Exception as e:
    SAFE=False;row['abort']=str(e);f.write(json.dumps(row)+'\n');f.flush();(OUT/'safety-abort.json').write_text(json.dumps(row))
    try:os.killpg(pid,signal.SIGTERM)
    except ProcessLookupError:pass
    return
   stop.wait(1)
def cpu():
 try:
  f=pathlib.Path('/proc/'+str(P.pid)+'/stat').read_text().rsplit(')',1)[1].split();return(int(f[11])+int(f[12]))/os.sysconf('SC_CLK_TCK')
 except FileNotFoundError:return 0

def capping_us():
 t=command(['nvidia-smi','-q','-d','PERFORMANCE']);m=re.search(r'SW Power Capping\s*:\s*([0-9]+) us',t);return int(m.group(1))
def set_power(w):
 subprocess.run(['sudo','-n','nvidia-smi','-pl',str(w)],check=True,timeout=30,capture_output=True)
 got=float(command(['nvidia-smi','--query-gpu=power.limit','--format=csv,noheader,nounits']));assert abs(got-w)<0.5,(w,got)
def set_clock(mhz):
 subprocess.run(['sudo','-n','nvidia-smi','-lgc',f'405,{mhz}'],check=True,timeout=30,capture_output=True)
def start_engine(kind,out):
 global P,MON,READER,STOP,ENGINE,ARM_TIMER
 ENGINE=kind;env=os.environ.copy();env.pop('LD_PRELOAD',None);env.pop('LD_LIBRARY_PATH',None)
 arm=ARMS[CURRENT_LABEL.rsplit('-',1)[0]];env.update(arm['env'])
 if 'power' in arm:set_power(arm['power'])
 if 'clock' in arm:set_clock(arm['clock'])
 (out/'power.json').write_text(json.dumps({'limit_w':arm.get('power'),'capping_us_start':capping_us()}))
 if arm['lib']:env['LD_LIBRARY_PATH']=arm['lib']
 args=[arm['exe'],*arm['args']];args[args.index('--conversation-spill-dir')+1]=str(out/'spill')
 (out/'env.json').write_text(json.dumps(arm['env'],indent=1))
 (out/'command.json').write_text(json.dumps(args,indent=2));q=queue.Queue();outlog=(out/'stdout.log').open('x');err=(out/'stderr.log').open('x');since=datetime.datetime.now(datetime.timezone.utc).isoformat()
 P=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=err,text=True,bufsize=1,env=env,start_new_session=True)
 def expire(pid):
  (out/'deadline.json').write_text(json.dumps({'expired':True,'seconds':ARM_S}))
  try:os.killpg(pid,signal.SIGTERM)
  except ProcessLookupError:pass
 ARM_TIMER=threading.Timer(ARM_S,expire,args=(P.pid,));ARM_TIMER.start()
 def read():
  try:
   for line in P.stdout:outlog.write(line);outlog.flush();q.put(line.strip())
  finally:q.put(None);outlog.close();err.close()
 READER=threading.Thread(target=read);READER.start();STOP=threading.Event();MON=threading.Thread(target=monitor,args=(P.pid,out,kind,since,STOP));MON.start();armstart=time.monotonic()
 def get():
  while True:
   if not SAFE:raise Halt('Safety monitor stopped comparison')
   if time.monotonic()>DEADLINE or time.monotonic()-armstart>ARM_S:raise Halt('Comparison/arm deadline')
   try:l=q.get(timeout=1)
   except queue.Empty:continue
   if l is None:raise Halt('Native stdout closed; exit='+str(P.poll()))
   if l.startswith('ERR '):raise Halt(l)
   return l
 if kind=='strata':
  while True:
   l=get()
   if l.startswith('READY '):assert int(l.split()[1])==262144;break
 else:
  for _ in range(90):
   if not SAFE or P.poll()is not None:raise Halt('Llama startup failed')
   try:
    with urllib.request.urlopen('http://127.0.0.1:8113/health',timeout=2)as r:
     if json.load(r).get('status')=='ok':break
   except OSError:pass
   time.sleep(1)
  else:raise Halt('Llama readiness timeout')
  with urllib.request.urlopen('http://127.0.0.1:8113/props',timeout=5)as r:assert json.load(r)['default_generation_settings']['n_ctx']==262144
 print(kind,'ready in',round(time.monotonic()-armstart,3),'seconds',flush=True)
 return get,armstart

def clean_json(s):
 s=s.strip()
 if s.startswith('```'):s=s.split('\n',1)[1].rsplit('```',1)[0].strip()
 return json.loads(s)
def quality(name,text):
 if name=='arithmetic':return text.strip()=='391'
 if name=='json':
  try:return clean_json(text)=={'primes':[2,3,5,7,11]}
  except ValueError:return False
 if name=='code':
  s=text.strip()
  if s.startswith('```'):s=s.split('\n',1)[1].rsplit('```',1)[0].strip()
  import ast
  try:
   tree=ast.parse(s);fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef));ret=next(n for n in fn.body if isinstance(n,ast.Return));return fn.name=='square'and len(fn.args.args)==1 and fn.args.args[0].arg=='x'and isinstance(ret.value,ast.BinOp)and isinstance(ret.value.op,ast.Mult)and all(isinstance(n,ast.Name)and n.id=='x'for n in[ret.value.left,ret.value.right])
  except(SyntaxError,StopIteration):return False
 raise ValueError(name)
def request(kind,case,get,tokenizer,forced):
 t=time.monotonic();c=cpu();cap=case['max_new']
 if kind=='strata':
  bias=' logit_bias=248046:-100,248044:-100'if forced else''
  P.stdin.write('GEN '+str(cap)+' ckpt=0'+bias+' '+','.join(map(str,case['tokens']))+'\n');P.stdin.flush();ids=[]
  while True:
   line=get()
   if line.startswith('T '):ids.append(int(line.split()[1]))
   elif line.startswith('DONE '):break
  v=line.split();n=int(v[1]);pn=int(v[2]);pp=float(v[3]);dec=float(v[4]);reused=int(v[8]);assert n==len(ids)and pn==len(case['tokens'])
  IDS[:]=ids;text=tokenizer.decode(ids).replace('<|im_end|>','').replace('<|endoftext|>','').strip();meta={'native_done':line,'draft_accepted':int(v[6]),'draft_offered':int(v[7]),'expert_hits':int(v[9]),'expert_lookups':int(v[10]),'ids':list(ids)}
 else:
  body={'prompt':case['tokens'],'n_predict':cap,'temperature':0,'seed':1234,'cache_prompt':False,'ignore_eos':forced}
  if forced:body['logit_bias']=[[248046,False],[248044,False]]
  r=post('http://127.0.0.1:8113/completion',body);assert'error'not in r,r
  z=r['timings'];n=z['predicted_n'];pn=z['prompt_n'];pp=z['prompt_ms'];dec=z['predicted_ms'];reused=z['cache_n'];text=r['content'].strip();meta={'timings':z}
 wall=time.monotonic()-t;row={'case':case['name'],'input_tokens':pn,'output_tokens':n,'prompt_ms':pp,'decode_ms':dec,'prefill_tps':pn*1000/pp,'decode_tps_common':max(n-1,0)*1000/dec if dec else 0,'decode_tps_native':(n if kind=='strata'else max(n-1,0))*1000/dec if dec else 0,'wall_s':wall,'cpu_s':cpu()-c,'reused_tokens':reused,'answer':text,**meta}
 assert reused==0,row
 if forced:assert n==cap,(kind,case['name'],n,cap)
 if forced and case['name']!='warmup':assert meta.get('draft_offered',0)>0,'Drafter produced no actual drafts'
 return row

def main():
 global OWNED,DEADLINE,CURRENT_LABEL
 if OUT.exists():raise Halt('Existing comparison output: inspect, never automatically replay')
 OUT.mkdir(mode=0o700)
 sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'terminal/tools'));from strata_tokenizer import Tokenizer
 base=json.loads((ROOT/'baseline-config.json').read_text());tokenizer=Tokenizer.from_gguf(base['args'][base['args'].index('--native')+1]);fixtures=json.loads((ROOT/FIXFILE).read_text());checks=json.loads((ROOT/'fixtures.json').read_text())
 order=json.loads(os.environ['QWEN4_ORDER']);global ARMS;ARMS=json.loads((ROOT/'arms.json').read_text())
 config={'created':datetime.datetime.now(datetime.timezone.utc).isoformat(),'context':262144,'inputs':[8192,32768],'output':512,'arms':order,'arms_sha256':hashlib.sha256((ROOT/'arms.json').read_bytes()).hexdigest(),'fixtures':FIXFILE,'fixtures_sha256':hashlib.sha256((ROOT/FIXFILE).read_bytes()).hexdigest(),'source_sha256':hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest(),'note':'Content gate failures are recorded (GATE-FAIL) and scored as failures, not aborts; safety guards still abort. Input/source provenance only; ids recorded for diagnostics, acceptance is semantic'}
 (OUT/'contract.json').write_text(json.dumps(config,indent=2))
 with urllib.request.urlopen('http://192.168.1.208:8112/metrics',timeout=5)as r:live=json.load(r)['live']
 assert live['state']=='idle'and live['queued']==0,live
 OWNED=True;subprocess.run(['systemctl','--user','stop','strata-qwen4'],check=True,timeout=60);DEADLINE=time.monotonic()+int(os.environ.get('QWEN4_DEADLINE_S','9000'))
 allrows=[]
 for label in config['arms']:
  CURRENT_LABEL=label;kind='strata';out=OUT/label;out.mkdir();get,started=start_engine(kind,out)
  try:
   for case in checks:
    r=request(kind,case,get,tokenizer,False);r.update(arm=label,phase='quality',passed=quality(case['name'],r['answer']));allrows.append(r);(out/'quality.jsonl').open('a').write(json.dumps(r)+'\n')
    if not r['passed']:print('GATE-FAIL',label,case['name'],repr(r['answer'][:200]),flush=True)
   warm=fixtures[0]
   for _ in range(2):request(kind,warm,get,tokenizer,True)
   for case in fixtures[1:]:
    r=request(kind,case,get,tokenizer,True);ok=(all(x in r['answer']for x in case['must'])and not any(x in r['answer']for x in case['must_not']))if 'must' in case else all((m:=re.search(k+r'\D{0,48}([0-9]{6})(?![0-9])',r['answer'],re.I))and int(m.group(1))==v for k,v in case['expected'].items());r.update(arm=label,phase='scored',passed=bool(ok));allrows.append(r)
    with(out/'scored.jsonl').open('a')as f:f.write(json.dumps(r)+'\n')
    print(json.dumps({k:v for k,v in r.items()if k not in['answer','timings','native_done','ids']}),flush=True)
    if not ok:print('GATE-FAIL',label,case['name'],repr(r['answer'][:200]),flush=True)
   assert time.monotonic()-started<ARM_S
  finally:
   stop_child()
   pj=json.loads((out/'power.json').read_text());pj['capping_us_end']=capping_us();(out/'power.json').write_text(json.dumps(pj))
  (OUT/'results.json').write_text(json.dumps(allrows,indent=2));time.sleep(3)
 (OUT/'complete.json').write_text(json.dumps({'complete':True,'arms':len(config['arms']),'safety':SAFE}));print('All comparison arms complete; restoration follows.',flush=True)
for sig in(signal.SIGINT,signal.SIGTERM):signal.signal(sig,halt)
try:main()
except BaseException as e:
 if OUT.exists():(OUT/'failed.json').write_text(json.dumps({'error':str(e),'success':False}))
 print('Comparison stopped:',str(e),flush=True);raise
finally:
 stop_child()
 set_power(100);set_clock(int(os.environ.get("QWEN4_RESTORE_CLOCK","1500")))
 if OWNED and SAFE:
  subprocess.run(['systemctl','--user','start','strata-qwen4'],check=True,timeout=60)
  for _ in range(60):
   try:
    with urllib.request.urlopen('http://192.168.1.208:8112/health',timeout=2)as r:
     if json.load(r).get('status')=='ok':print('Production Strata restored and healthy.',flush=True);break
   except OSError:pass
   time.sleep(1)
  else:raise RuntimeError('Production restoration not ready')
 elif OWNED:print('Safety stop; no automatic production restart. Inspection required.',flush=True)

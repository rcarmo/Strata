#!/usr/bin/env python3
"""Guarded winner-only validation/profiling; no deployment or policy mutation."""
import argparse,datetime,json,os,pathlib,queue,re,signal,subprocess,sys,threading,time,urllib.request
A=argparse.ArgumentParser();A.add_argument('--mode',choices=['normal','cpu','heap'],default='normal');A.add_argument('--arm',required=True);a=A.parse_args()
ROOT=pathlib.Path(os.environ['STRATA_QWEN4_RUN']);OUT=ROOT/('profile-'+a.arm+'-'+a.mode);P=None;PID=None;PERF=None;OWNED=False;SAFE=True;STOP=threading.Event();MON=None;READER=None;LOGS=[]
class Halt(Exception):pass
def halt(*_):raise Halt('Winner qualification cancelled')
def kill_native():
 if P is not None and P.poll()is None:
  try:os.killpg(P.pid,signal.SIGTERM)
  except ProcessLookupError:pass
def monitor(since):
 global SAFE
 with(OUT/'telemetry.jsonl').open('x')as f:
  i=0
  while not STOP.is_set():
   row={'at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
   try:
    s=subprocess.check_output(['nvidia-smi','--query-gpu=temperature.gpu,memory.used,memory.total,utilization.gpu,power.draw,clocks.sm','--format=csv,noheader,nounits'],text=True,timeout=10).strip();row['gpu']=s;g=[float(x)for x in s.split(',')]
    if g[0]>=72 or g[2]-g[1]<960:raise Halt('Temperature/free-VRAM guard')
    if i%5==0:
     p=subprocess.run(['sudo','-n','journalctl','-k','--since',since,'--quiet','--no-pager','-o','cat','-g','NVRM: Xid|GPU has fallen off'],text=True,capture_output=True,timeout=10)
     if p.returncode not in[0,1]or p.stderr or p.stdout.strip():raise Halt('GPU fault/observation: '+p.stdout+p.stderr)
    if PID and pathlib.Path('/proc/'+str(PID)+'/status').exists():row['status']=pathlib.Path('/proc/'+str(PID)+'/status').read_text()
    i+=1;f.write(json.dumps(row)+'\n');f.flush()
   except Exception as e:
    SAFE=False;row['abort']=str(e);f.write(json.dumps(row)+'\n');f.flush();kill_native();return
   STOP.wait(1)
def native_pid(pid):
 todo=[pid]
 while todo:
  n=todo.pop()
  try:
   if pathlib.Path('/proc/'+str(n)+'/exe').resolve().name=='strata':return n
   todo.extend(int(x)for x in pathlib.Path('/proc/'+str(n)+'/task/'+str(n)+'/children').read_text().split())
  except FileNotFoundError:pass
 raise Halt('Native profiler child not found')
def unjson(s):
 s=s.strip()
 if s.startswith('```'):s=s.split('\n',1)[1].rsplit('```',1)[0].strip()
 return json.loads(s)
def check(case,text):
 if'expected_json'in case:
  try:return unjson(text)==case['expected_json']
  except ValueError:return False
 if case['name']=='arithmetic':return text.strip()=='391'
 if case['name']=='json':
  try:return unjson(text)=={'primes':[2,3,5,7,11]}
  except ValueError:return False
 if case['name']=='code':
  import ast
  s=text.strip()
  if s.startswith('```'):s=s.split('\n',1)[1].rsplit('```',1)[0].strip()
  try:
   fn=next(n for n in ast.parse(s).body if isinstance(n,ast.FunctionDef));r=next(n for n in fn.body if isinstance(n,ast.Return));return fn.name=='square'and len(fn.args.args)==1 and fn.args.args[0].arg=='x'and isinstance(r.value,ast.BinOp)and isinstance(r.value.op,ast.Mult)and all(isinstance(n,ast.Name)and n.id=='x'for n in[r.value.left,r.value.right])
  except(SyntaxError,StopIteration):return False
 return True

def main():
 global P,PID,OWNED,MON,READER,PERF
 if OUT.exists():raise Halt('Existing winner run: inspect before retry')
 OUT.mkdir(mode=0o700)
 sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'terminal/tools'));from strata_tokenizer import Tokenizer
 base=json.loads((ROOT/'baseline-config.json').read_text());arm=json.loads((ROOT/'arms.json').read_text())[a.arm];tokenizer=Tokenizer.from_gguf(base['args'][base['args'].index('--native')+1])
 with urllib.request.urlopen('http://192.168.1.208:8112/metrics',timeout=5)as r:live=json.load(r)['live']
 assert live['state']=='idle'and live['queued']==0,live
 OWNED=True;subprocess.run(['systemctl','--user','stop','strata-qwen4'],check=True,timeout=60)
 args=[arm['exe'],*arm['args']];assert args[args.index('--vram-reserve-mib')+1]=='2048';args[args.index('--conversation-spill-dir')+1]=str(OUT/'spill');env=os.environ.copy();env.pop('LD_LIBRARY_PATH',None);env.update(arm['env'])
 if arm['lib']:env['LD_LIBRARY_PATH']=arm['lib']
 if a.mode=='heap':
  wrapper=OUT/'heaptrack-local.sh';s=pathlib.Path('/usr/bin/heaptrack').read_text();s=re.sub(r'^EXE_PATH=.*$', 'EXE_PATH=/usr/bin',s,flags=re.M);s=s.replace('pipe=/tmp/heaptrack_fifo$$','pipe=${TMPDIR:?}/heaptrack_fifo$$');wrapper.write_text(s);assert'pipe=/tmp/heaptrack_fifo$$'not in s
  args=['/bin/sh',str(wrapper),'--record-only','-o',str(OUT/'heap'),*args]
 (OUT/'command.json').write_text(json.dumps(args,indent=2));start=time.monotonic();since=datetime.datetime.now(datetime.timezone.utc).isoformat();q=queue.Queue();outlog=(OUT/'stdout.log').open('x');err=(OUT/'stderr.log').open('x');LOGS.extend([outlog,err])
 P=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=err,text=True,bufsize=1,env=env,start_new_session=True)
 def read():
  for line in P.stdout:outlog.write(line);outlog.flush();q.put(line.strip())
  q.put(None)
 READER=threading.Thread(target=read);READER.start();MON=threading.Thread(target=monitor,args=(since,));MON.start()
 def get():
  while True:
   if not SAFE:raise Halt('Safety monitor stopped winner run')
   if time.monotonic()-start>600:raise Halt('Winner native deadline')
   try:line=q.get(timeout=1)
   except queue.Empty:continue
   if line is None:raise Halt('Native stdout closed')
   if line.startswith('ERR '):raise Halt(line)
   return line
 while True:
  line=get()
  if line.startswith('READY '):assert int(line.split()[1])==262144;break
 PID=native_pid(P.pid);print('Winner',a.mode,'READY; native pid',PID,flush=True)
 def request(case,forced=False):
  t=time.monotonic();ids=[];bias=' logit_bias=248046:-100,248044:-100'if forced else'';P.stdin.write('GEN '+str(case['max_new'])+' ckpt=0'+bias+' '+','.join(map(str,case['tokens']))+'\n');P.stdin.flush()
  while True:
   line=get()
   if line.startswith('T '):ids.append(int(line.split()[1]))
   elif line.startswith('DONE '):break
  d=line.split();text=tokenizer.decode(ids).replace('<|im_end|>','').replace('<|endoftext|>','').strip();assert int(d[1])==len(ids)and int(d[2])==len(case['tokens'])and int(d[8])==0
  if forced:assert len(ids)==case['max_new']
  r={'case':case['name'],'passed':check(case,text),'text':text,'input_tokens':len(case['tokens']),'output_tokens':len(ids),'wall_s':time.monotonic()-t,'native_done':line}
  with(OUT/'results.jsonl').open('a')as f:f.write(json.dumps(r)+'\n')
  print(json.dumps({k:v for k,v in r.items()if k!='text'}),flush=True);assert r['passed'],(r['case'],text)
  return r
 results=[]
 if a.mode=='normal':
  for case in json.loads((ROOT/'winner-fixtures.json').read_text()):results.append(request(case))
 else:
  case=json.loads((ROOT/'profile-fixture.json').read_text());warm={**case,'max_new':128};request(warm,True)
  if a.mode=='cpu':
   cache=ROOT.parents[1]/'cache/perf';cache.mkdir(parents=True,exist_ok=True);perferr=(OUT/'perf.log').open('x');LOGS.append(perferr)
   PERF=subprocess.Popen(['sudo','-n','perf','--buildid-dir',str(cache),'record','--no-buildid-cache','-e','cpu-clock:u','-F','19','--call-graph','fp','-m','256','-p',str(PID),'-o',str(OUT/'cpu.perf.data'),'--','sleep','18'],stdout=perferr,stderr=perferr)
  for _ in range(2):results.append(request(case,True))
  if PERF is not None:assert PERF.wait(timeout=30)==0
 P.stdin.write('QUIT\n');P.stdin.flush();rc=P.wait(timeout=45);assert rc==0
 (OUT/'summary.json').write_text(json.dumps({'passed':True,'mode':a.mode,'checks':len(results),'returncode':rc,'safety':SAFE,'elapsed_s':time.monotonic()-start},indent=2))
for sig in(signal.SIGINT,signal.SIGTERM):signal.signal(sig,halt)
try:main()
except BaseException as e:
 if OUT.exists():(OUT/'failed.json').write_text(json.dumps({'error':str(e),'success':False}))
 print('Winner qualification stopped:',str(e),flush=True);raise
finally:
 STOP.set();kill_native()
 if P is not None:
  try:P.wait(timeout=30)
  except subprocess.TimeoutExpired:os.killpg(P.pid,signal.SIGKILL);P.wait(timeout=10)
 if PERF is not None and PERF.poll()is None:PERF.wait(timeout=30)
 if MON is not None:MON.join(timeout=20);assert not MON.is_alive()
 if READER is not None:READER.join(timeout=10);assert not READER.is_alive()
 for f in LOGS:f.close()
 if OWNED and SAFE:
  subprocess.run(['systemctl','--user','start','strata-qwen4'],check=True,timeout=60)
  for _ in range(60):
   try:
    with urllib.request.urlopen('http://192.168.1.208:8112/health',timeout=2)as r:
     if json.load(r).get('status')=='ok':print('Production Strata restored and healthy.',flush=True);break
   except OSError:pass
   time.sleep(1)
  else:raise RuntimeError('Production restoration not ready')
 elif OWNED:print('Safety stop; inspect before restarting production.',flush=True)

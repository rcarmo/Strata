#!/usr/bin/env python3
"""Install the staged 0.1.77 sm_86 bundle and switch production to DFlash2 at an idle boundary.
Keeps the current config/unit as rollbacks; never deletes the old bundle. Usage: promote-qwen4-077.py '<json overrides>'"""
import json,os,pathlib,shutil,subprocess,sys,time,urllib.request
H=pathlib.Path('/home/agent');LIB=H/'.local/lib/strata';STAGE=pathlib.Path('/workspace/tmp/strata/build/qwen4-077-sm86/stage')
ENG=LIB/'qwen4-0.1.77-sm86-cuda12';SVC=LIB/'qwen4-service-0.1.77';CFG=H/'.config/strata/qwen4.json';UNIT=H/'.config/systemd/user/strata-qwen4.service'
RB_CFG=H/'.config/strata/qwen4-engine-0.1.75.1-mtp.json';RB_UNIT=UNIT.with_name('strata-qwen4.service.before-0.1.77')
PACK=H/'.local/share/strata-qwen4/dflash2/qwen4-35b-a3b-dflash2.q4_0-selq4.pack'
over=json.loads(sys.argv[1]) if len(sys.argv)>1 else {}
for p in(ENG,SVC,RB_CFG,RB_UNIT):assert not p.exists(),f'{p} exists: inspect first'
assert PACK.is_file() and (STAGE/'engine/strata').is_file() and (STAGE/'service/terminal/serve/server.py').is_file()
with urllib.request.urlopen('http://192.168.1.208:8112/metrics',timeout=5)as r:live=json.load(r)['live']
assert live['state']=='idle' and live['queued']==0,live
shutil.copytree(STAGE/'engine',ENG,symlinks=True);shutil.copytree(STAGE/'service',SVC,symlinks=True)
old=(LIB/'qwen4-service-0.1.75.1/serve.sh').read_text();assert old.count('qwen4-service-0.1.75.1')==1
(SVC/'serve.sh').write_text(old.replace('qwen4-service-0.1.75.1','qwen4-service-0.1.77'));(SVC/'serve.sh').chmod(0o755)
cfg=json.loads(CFG.read_text());shutil.copy2(CFG,RB_CFG);RB_CFG.chmod(0o600);shutil.copy2(UNIT,RB_UNIT)
a=cfg['args']
for f in('--spec','--mtp','--spec-min-p'):i=a.index(f);del a[i:i+2]
for f,v in over.get('args',{}).items():a[a.index(f)+1]=v
cfg.update(exe=str(ENG/'strata'),lib_dirs=[str(ENG)],cwd=str(ENG),drafting='dflash2',dflash2={'pack':str(PACK),'family':'qwen4','tap':'block-input'},user_args=['--draft-conf',over.get('conf','0.5')])
cfg['env'].update({k:'1' for k in 'STRATA_Q8_V70 STRATA_MMVQ_IL_86Q STRATA_ATTN_PF STRATA_MOE_SH9 STRATA_HC_Q8_UP32 STRATA_UC_SWZ'.split()})
tmp=CFG.with_suffix('.json.new');tmp.write_text(json.dumps(cfg,indent=2)+'\n');tmp.chmod(0o600)
u=UNIT.read_text();assert u.count('qwen4-service-0.1.75.1')==2,u;UNIT.write_text(u.replace('qwen4-service-0.1.75.1','qwen4-service-0.1.77'))
os.replace(tmp,CFG);subprocess.run(['systemctl','--user','daemon-reload'],check=True)
with urllib.request.urlopen('http://192.168.1.208:8112/metrics',timeout=5)as r:live=json.load(r)['live']
assert live['state']=='idle' and live['queued']==0,live
subprocess.run(['systemctl','--user','restart','strata-qwen4'],check=True,timeout=120)
for _ in range(120):
 try:
  with urllib.request.urlopen('http://192.168.1.208:8112/health',timeout=2)as r:
   if json.load(r).get('status')=='ok':print('Promoted: 0.1.77 sm_86 + DFlash2 healthy');break
 except OSError:pass
 time.sleep(1)
else:raise SystemExit('Not healthy: roll back with RB_CFG/RB_UNIT')

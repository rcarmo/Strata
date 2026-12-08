#!/usr/bin/env python3
"""Summarise a compare-qwen4-arms run: median decode/prefill per arm and case, ratios versus a reference arm within each round, acceptance and gate failures."""
import json,os,pathlib,statistics as st,sys,math,collections
out=pathlib.Path(os.environ['STRATA_QWEN4_RUN'])/os.environ.get('QWEN4_COMPARE_OUT','compare');ref=sys.argv[1] if len(sys.argv)>1 else 'L'
rows=[json.loads(l) for d in sorted(out.iterdir()) if d.is_dir() if (d/'scored.jsonl').exists() for l in (d/'scored.jsonl').open()] if out.is_dir() else []
by=collections.defaultdict(list)
for r in rows:a,rd=r['arm'].rsplit('-',1);by[(a,r['case'])].append(r)
arms=sorted({k[0] for k in by},key=lambda a:(a!=ref,a));cases=sorted({k[1] for k in by})
print('decode tok/s median [runs] | prefill tok/s median | accept% | fails')
for a in arms:
 print(a)
 for c in cases:
  x=by.get((a,c),[])
  if not x:continue
  d=[r['decode_tps_common']for r in x];p=[r['prefill_tps']for r in x];acc=sum(r['draft_accepted']for r in x)/max(1,sum(r['draft_offered']for r in x))
  print(f'  {c:14s} {st.median(d):6.1f} {sorted(round(v,1) for v in d)}  pf {st.median(p):6.0f}  acc {100*acc:5.1f}  fails {sum(not r["passed"] for r in x)}')
# within-round paired ratios versus ref, geometric mean over cases
idx={(r['arm'],r['case']):r for r in rows}
rounds=sorted({r['arm'].rsplit('-',1)[1] for r in rows})
print(f'\npaired decode ratio vs {ref} (geomean over cases per round; median of rounds)')
for a in arms:
 if a==ref:continue
 per=[];percase=collections.defaultdict(list)
 for rd in rounds:
  g=[]
  for c in cases:
   x,y=idx.get((f'{a}-{rd}',c)),idx.get((f'{ref}-{rd}',c))
   if x and y:g.append(x['decode_tps_common']/y['decode_tps_common']);percase[c].append(g[-1])
  if g:per.append(math.exp(sum(map(math.log,g))/len(g)))
 if per:print(f'  {a:4s} rounds {[f"{100*(v-1):+.1f}%" for v in per]} median {100*(st.median(per)-1):+.2f}%  per-case median '+' '.join(f'{c}:{100*(st.median(v)-1):+.1f}%' for c,v in percase.items()))

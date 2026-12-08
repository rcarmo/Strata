#!/usr/bin/env python3
"""Append two scored coding cases to comparison-fixtures.json: a whole-file rename (copy-heavy) and fresh code generation. Gates are semantic (required identifiers)."""
import json,os,pathlib,sys
repo=pathlib.Path(__file__).resolve().parents[1];sys.path.insert(0,str(repo/'terminal/tools'))
from strata_tokenizer import Tokenizer
root=pathlib.Path(os.environ['STRATA_QWEN4_RUN']);cfg=json.loads((root/'baseline-config.json').read_text());t=Tokenizer.from_gguf(cfg['args'][cfg['args'].index('--native')+1])
def render(s):return '<|im_start|>system\nReasoning effort is set to off.<|im_end|>\n<|im_start|>user\n'+s+'<|im_end|>\n<|im_start|>assistant\n<think></think>'
fx=json.loads((root/'comparison-fixtures.json').read_text());fx=[c for c in fx if c['name']not in('code-edit','code-gen')]
src=''.join((repo/'terminal/strata_control/user_args.py').read_text().splitlines(keepends=True)[38:92])  # lines 39-92: flag_of and its call sites fit in 512 output tokens
edit=render('Here is part of a Python module.\n\n```python\n'+src+'```\n\nRename the function `flag_of` to `leading_flag` everywhere, including every call site. Print the whole modified code in one python code block, with no explanation.')
gen=render('Write a complete Python module implementing an asyncio job scheduler with priorities, per-job cancellation, retry with exponential backoff and a bounded worker pool. Include type hints and docstrings, then unittest tests. Output only code.')
fx+= [{'name':'code-edit','prompt':edit,'tokens':t.encode(edit,parse_special=True),'max_new':512,'must':['def leading_flag(','leading_flag(g) not in mine'],'must_not':['def flag_of(','flag_of(g)']},
      {'name':'code-gen','prompt':gen,'tokens':t.encode(gen,parse_special=True),'max_new':512,'must':['import asyncio','class '],'must_not':[]}]
(root/'comparison-fixtures.json').write_text(json.dumps(fx));print({c['name']:len(c['tokens'])for c in fx})

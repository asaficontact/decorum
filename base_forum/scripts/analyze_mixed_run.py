#!/usr/bin/env python3
"""Analyze a completed mixed-difficulty run, including recorded-log verifier diagnostics.

Requires matplotlib/numpy. Reads jobs and task definitions; writes only to --out.
Case interpretations live in <out>/case-findings.json and are evidence-reviewed, not inferred from grades.
"""
from __future__ import annotations

import argparse
import ast
import collections
import contextlib
import hashlib
import html
import io
import json
import math
import re
import runpy
import statistics
import zipfile
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, Patch
from matplotlib.ticker import MaxNLocator, FuncFormatter
import numpy as np

from analyze_job import (load_job, setup_style, heading, save, inline_svg, write_csv, stamp,
                         seconds, plot_runtime, plot_cost, plot_prompt, haxis,
                         BLUE, TEAL, ORANGE, PURPLE, GRAY, INK, MUTED, GRID,
                         PHASES, PHASE_NAMES, PHASE_COLORS, TOOL_GROUPS)

BANDS=['very hard','hard','medium']
COLORS={'PASSED':TEAL,'FAILED':ORANGE,'MISSING':GRAY,'SKIPPED':PURPLE,'ERROR':'#A94E51'}
METRICS=['cost_usd','runtime_min','prompt_tokens','input','cache_read','cache_write','output',
         'llm_calls','tool_calls','tool_errors','agent_errors','workers','threads','posts',
         'finish_reports','forum_deliveries','refusals','tests_passed','tests_reported']


def read(p):return json.loads(p.read_text())


def list_value(v):
    if isinstance(v,list):return v
    try:return json.loads(v)
    except json.JSONDecodeError:return ast.literal_eval(v)


def public_evidence(text):
    text=re.sub(r'Bearer\s+[A-Za-z0-9._-]{20,}','Bearer [redacted]',text)
    text=re.sub(r'sk-[A-Za-z0-9_-]{20,}','[redacted]',text)
    return text


def extract_tools(trial,used):
    rows=[]
    for sp in (trial/'agent/decorum/sessions').rglob('*.jsonl'):
        used(sp);calls={};agent=sp.parent.name
        for lineno,line in enumerate(sp.read_text().splitlines(),1):
            if not line.strip():continue
            e=json.loads(line);m=e.get('message',{})
            if m.get('role')=='assistant':
                for c in m.get('content',[]):
                    if c.get('type')=='toolCall':calls[c['id']]=(c,e.get('timestamp'),lineno)
            if m.get('role')!='toolResult':continue
            c,start,call_line=calls.get(m.get('toolCallId'),({},None,None));args=c.get('arguments',{})
            content=m.get('content',[])
            text=content if isinstance(content,str) else '\n'.join(x.get('text','') for x in content if isinstance(x,dict))
            rows.append(dict(agent=agent,tool=c.get('name',m.get('toolName')),command=args.get('command',''),
                             path=args.get('path'),result=text,error=bool(m.get('isError')),started_at=start,
                             finished_at=e.get('timestamp'),source=str(sp),line=lineno,call_line=call_line))
    return rows


def audit_verifier(trial,task_path,used):
    paths={n:trial/'verifier'/n for n in ['test-stdout.txt','run-script-stdout.txt','run-script-stderr.txt','output.json']}
    for p in paths.values():used(p)
    stdout=paths['run-script-stdout.txt'].read_text();stderr=paths['run-script-stderr.txt'].read_text()
    summary=paths['test-stdout.txt'].read_text();official=read(paths['output.json'])['tests']
    parser=task_path/'tests/parser.py';config=task_path/'tests/config.json';runner=task_path/'tests/run_script.sh'
    for p in [parser,config,runner,task_path/'tests/test.sh',task_path/'tests/test_patch.patch',task_path/'solution/gold_patch.diff']:used(p)
    # Reproduce the original parser against its saved logs, without running tests or writing source artifacts.
    with contextlib.redirect_stdout(io.StringIO()) as captured:
        mod=runpy.run_path(str(parser),run_name='decorum_read_only_parser_audit')
        reproduced=mod['parse_test_output'](stdout,stderr)
    actual={t['name']:t['status'] for t in official}
    assert {t.name:t.status.name for t in reproduced}==actual,trial
    # Decode complete JSON objects, rather than assuming brackets cannot occur inside error objects.
    raw=[];decoder=json.JSONDecoder()
    for match in re.finditer(r'(?m)^\{',stdout):
        try:obj,_=decoder.raw_decode(stdout,match.start())
        except json.JSONDecodeError:continue
        if isinstance(obj,dict) and isinstance(obj.get('tests'),list) and 'stats' in obj:raw.append(obj)
    diag={};failures=[]
    for obj in raw:
        for group,status in [('passes','PASSED'),('pending','SKIPPED'),('failures','FAILED')]:
            for t in obj.get(group,[]) or []:
                file=t.get('file','').removeprefix('/app/');full=t.get('fullTitle','')
                if '_parse_full_title' in mod:
                    name=mod['_parse_full_title'](full,t.get('title',''),t.get('file',''))
                else:
                    match=re.search(r'(\S+)::',full)
                    if match:file=match.group(1)
                    name=file+' | '+full.replace(file+'::','')
                diag[name]=status
                if group=='failures':
                    error=t.get('err') or {}
                    failures.append(dict(name=name,message=public_evidence(error.get('message',''))[:1000],code=error.get('code')))
    conf=read(config);required=[];counts={}
    for group in ['fail_to_pass','pass_to_pass']:
        names=set(list_value(conf[group]));counts[group]={status:sum(actual.get(n,'MISSING')==status for n in names) for status in COLORS}
        counts[group]['required']=len(names)
        counts[group]['diagnostic_passed']=sum(diag.get(n)=='PASSED' for n in names) if raw else None
        counts[group]['diagnostic_failed']=sum(diag.get(n)=='FAILED' for n in names) if raw else None
        for name in sorted(names):required.append(dict(group=group,name=name,status=actual.get(name,'MISSING'),diagnostic_status=diag.get(name) if raw else None))
    all_names={r['name'] for r in required};assert len(all_names)==len(required),'overlapping requirement lists'
    total={status:sum(r['status']==status for r in required) for status in COLORS};total['required']=len(required)
    rawstats=[{k:v for k,v in o.get('stats',{}).items() if k in ['tests','passes','failures','pending','duration']} for o in raw]
    return dict(counts=counts,total=total,required=required,raw_stats=rawstats,raw_failures=failures,
                parser_reproduced=True,parser_diagnostic=public_evidence(captured.getvalue()).strip()[:500],
                empty_fallback=any(o.get('stats',{}).get('tests')==0 for o in raw),
                runner_timeout_120='timeout 120 ' in runner.read_text(),
                grader_decode_error='Failed to decode JSON' in summary,
                failure_messages=dict(collections.Counter(f['message'].split('\n')[0] for f in failures)))


def title(fig,name,subtitle):heading(fig,name,subtitle)


def grade_label(r):return 'PASS' if r['passed'] else 'FAIL'


def outcomes(ax,rs,key,label,scale=1,labels=False):
    y=haxis(ax,rs,labels)
    vals=[r[key]/scale for r in rs]
    ax.barh(y,vals,color=[TEAL if r['passed'] else ORANGE for r in rs],height=.62)
    for i,(r,v) in enumerate(zip(rs,vals)):
        text=f'${v:.2f}' if key=='cost_usd' else (f'{v:.0f}' if key=='tool_errors' else f'{v:.1f}')
        ax.text(v,i,'  '+text,va='center',fontsize=9)
    ax.set_xlim(0,max(vals)*1.23);ax.set_xlabel(label)


def grade_legend(ax):
    ax.legend(handles=[Patch(facecolor=TEAL,label='Pass'),Patch(facecolor=ORANGE,label='Zero reward')],loc='upper left',bbox_to_anchor=(0,-.12),frameon=False,ncol=2,fontsize=9)


def requirement_bars(ax,rs,target=False,labels=True):
    y=haxis(ax,rs,labels);left=np.zeros(len(rs))
    for status in ['PASSED','FAILED','MISSING','SKIPPED','ERROR']:
        values=np.array([(r['verifier_audit']['counts']['fail_to_pass'] if target else r['verifier_audit']['total'])[status] for r in rs])
        if not values.any():continue
        ax.barh(y,values,left=left,height=.62,color=COLORS[status],label=status.title());left+=values
    for i,r in enumerate(rs):
        counts=r['verifier_audit']['counts']['fail_to_pass'] if target else r['verifier_audit']['total']
        ax.text(left[i],i,f"  {counts['PASSED']}/{counts['required']}",va='center',fontsize=9)
    ax.set_xlim(0,max(left)*1.3)
    ax.set_xlabel('Required checks, using official parsed output')
    ax.legend(loc='upper left',bbox_to_anchor=(0,-.12),ncol=3,frameon=False,fontsize=8.5)


def figures(rs,groups,overview,previous,out):
    setup_style();s=overview
    fig,axs=plt.subplots(2,2,figsize=(17,11))
    title(fig,'Kimi K2.7 · mixed-difficulty run',f"5/10 passes · ${s['cost_usd']:.2f} model cost · {s['prompt_tokens']/1e6:.2f}M prompt tokens · 7 very hard / 2 hard / 1 medium (historical UI bands)")
    outcomes(axs[0,0],rs,'runtime_min','Agent runtime (minutes)');axs[0,0].set_title('Runtime and final grade',loc='left',pad=12)
    outcomes(axs[0,1],rs,'cost_usd','Reported model cost (USD)');axs[0,1].set_title('Cost per task',loc='left',pad=12)
    plot_prompt(axs[1,0],rs,False)
    ax=axs[1,1];y=np.arange(3)
    ax.barh(y,[g['passed'] for g in groups],color=TEAL,label='Pass',height=.6)
    ax.barh(y,[g['tasks']-g['passed'] for g in groups],left=[g['passed'] for g in groups],color=ORANGE,label='Zero reward',height=.6)
    ax.set_yticks(y,[g['band'].title() for g in groups]);ax.invert_yaxis();ax.set_xlim(0,8.8)
    for i,g in enumerate(groups):ax.text(g['tasks']+.12,i,f"{g['passed']}/{g['tasks']} passed",va='center',fontsize=9)
    ax.set_xlabel('Tasks');ax.set_title('Outcomes by historical difficulty band',loc='left',pad=12);ax.xaxis.set_major_locator(MaxNLocator(integer=True));ax.grid(axis='x',color=GRID)
    grade_legend(axs[0,0]);grade_legend(axs[0,1])
    for ax in [axs[1,0],axs[1,1]]:ax.legend(loc='upper left',bbox_to_anchor=(0,-.14),ncol=3,frameon=False,fontsize=8.5)
    fig.text(.035,.012,'Official rewards are unchanged. Zero rewards include runner/timeout/parser issues as well as a confirmed code defect; see per-task findings.',fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.1,right=.97,top=.87,bottom=.12,hspace=.64,wspace=.3);save(fig,out,'00-overview')

    fig,axs=plt.subplots(1,2,figsize=(17,7.8),gridspec_kw={'width_ratios':[2,1]})
    title(fig,'01  Performance and elapsed time','Final grades: 5 pass / 5 zero reward · T03 reaches the 48-minute agent budget · elapsed trial time also includes setup and verification')
    plot_runtime(axs[0],rs);axs[0].legend(loc='upper left',bbox_to_anchor=(0,-.13),ncol=3,frameon=False,fontsize=8)
    outcomes(axs[1],rs,'runtime_min','Agent runtime (minutes)');grade_legend(axs[1]);axs[1].axvline(48,color=PURPLE,ls='--',lw=1)
    axs[1].set_title('Solving time and final grade',loc='left',pad=15)
    fig.subplots_adjust(left=.26,right=.98,top=.84,bottom=.18,wspace=.23);save(fig,out,'01-performance')

    fig,axs=plt.subplots(1,3,figsize=(17,7.2))
    title(fig,'02  Difficulty, success, cost and time','Bands come from old V1 model solve rates, not current K2.7 probabilities · tiny, selected groups; repository/language are confounded')
    ax=axs[0];y=np.arange(3)
    ax.barh(y,[g['passed']/g['tasks']*100 for g in groups],color=TEAL,height=.5)
    for i,g in enumerate(groups):ax.text(g['passed']/g['tasks']*100+2,i,f"{g['passed']}/{g['tasks']}",va='center')
    ax.set_yticks(y,[g['band'].title() for g in groups]);ax.invert_yaxis();ax.set_xlim(0,120);ax.set_xlabel('Observed pass rate (%)');ax.set_title('Task outcomes',loc='left',pad=12)
    for ax,key,label in [(axs[1],'cost_usd','Model cost per task (USD)'),(axs[2],'runtime_min','Agent runtime per task (minutes)')]:
        for i,band in enumerate(BANDS):
            selected=[r for r in rs if r['difficulty']==band]
            offsets=np.linspace(-.19,.19,len(selected)) if len(selected)>1 else [0]
            for r,off in zip(selected,offsets):
                ax.scatter(r[key],i+off,color=TEAL if r['passed'] else ORANGE,s=55,zorder=3)
                ax.annotate(r['label'],(r[key],i+off),xytext=(4,4),textcoords='offset points',fontsize=8)
        ax.set_yticks(y,[b.title() for b in BANDS]);ax.invert_yaxis();ax.grid(axis='x',color=GRID);ax.set_xlabel(label)
        ax.set_xlim(left=0,right=max(r[key] for r in rs)*1.24)
    axs[1].set_title('Every task shown',loc='left',pad=12);axs[2].set_title('Every task shown',loc='left',pad=12)
    grade_legend(axs[1]);grade_legend(axs[2]);fig.subplots_adjust(left=.09,right=.98,top=.81,bottom=.20,wspace=.45);save(fig,out,'02-difficulty')

    fig,axs=plt.subplots(1,2,figsize=(17,7.8),gridspec_kw={'width_ratios':[2,1]})
    title(fig,'03  Token consumption',f"{s['prompt_tokens']:,} prompt tokens + {s['output']:,} output · cache reads {s['cache_read']/s['prompt_tokens']:.1%} of prompt traffic; repeated context is counted")
    plot_prompt(axs[0],rs);axs[0].legend(loc='upper left',bbox_to_anchor=(0,-.13),ncol=3,frameon=False,fontsize=9)
    y=haxis(axs[1],rs,False);au=np.array([r['role_usage']['authority']['output']/1000 for r in rs]);wo=np.array([r['role_usage']['worker']['output']/1000 for r in rs])
    axs[1].barh(y,au,color=BLUE,label='Authority',height=.6);axs[1].barh(y,wo,left=au,color=TEAL,label='Workers',height=.6)
    axs[1].set_title('Output by role',loc='left',pad=15);axs[1].set_xlabel('Output tokens (thousands)');axs[1].legend(loc='upper left',bbox_to_anchor=(0,-.13),ncol=2,frameon=False)
    fig.subplots_adjust(left=.26,right=.98,top=.84,bottom=.18,wspace=.23);save(fig,out,'03-tokens')

    fig,axs=plt.subplots(1,2,figsize=(17,7.8),gridspec_kw={'width_ratios':[2.3,1]})
    title(fig,'04  Cost and allocation',f"${s['cost_usd']:.2f} total · ${s['cost_usd']/10:.2f} per attempted task · ${s['cost_usd']/s['passed']:.2f} per pass including all failed-task spend")
    plot_cost(axs[0],rs);axs[0].legend(loc='upper left',bbox_to_anchor=(0,-.13),ncol=2,frameon=False,fontsize=9)
    vals=[s['passed_task_cost_usd'],s['failed_task_cost_usd']]
    axs[1].bar([0,1],vals,color=[TEAL,ORANGE])
    for i,v in enumerate(vals):axs[1].text(i,v+.15,f'${v:.2f}',ha='center',fontweight='bold')
    axs[1].set_xticks([0,1],['5 passed\ntasks','5 zero-reward\ntasks']);axs[1].set_ylim(0,max(vals)*1.2);axs[1].set_ylabel('Model cost (USD)');axs[1].set_title('Spend by final outcome',loc='left',pad=15);axs[1].grid(axis='y',color=GRID)
    fig.subplots_adjust(left=.26,right=.98,top=.84,bottom=.18,wspace=.28);save(fig,out,'04-cost')

    fig,axs=plt.subplots(5,2,figsize=(15.5,20))
    title(fig,'05  Team structure and forum communication',f"10 authorities + {s['workers']} workers · {s['threads']} threads · {s['posts']} posts · arrows count briefs, finish reports and post deliveries")
    for ax,r in zip(axs.flat,rs):
        names=['authority',*r['worker_names']];pos={'authority':(.02,0)}
        for name,yy in zip(names[1:],np.linspace(.78,-.78,len(names)-1)):pos[name]=(.65,yy)
        for e in r['edges']:
            a,b,n=e['source'],e['target'],e['count']
            ax.add_patch(FancyArrowPatch(pos[a],pos[b],connectionstyle='arc3,rad=.14',arrowstyle='-|>',mutation_scale=10,color=BLUE if a=='authority' else TEAL,alpha=.7,linewidth=.7+.4*math.sqrt(n),shrinkA=18,shrinkB=18))
            if 'authority' in (a,b):
                worker=b if a=='authority' else a;t=.4 if a=='authority' else .63;x,yy=(1-t)*np.array(pos['authority'])+t*np.array(pos[worker])
                ax.text(x,yy+(.06 if a=='authority' else -.06),str(n),fontsize=8,ha='center',va='center',bbox=dict(facecolor='white',edgecolor='none',pad=.2))
        for i,name in enumerate(names):
            x,yy=pos[name];ax.scatter([x],[yy],s=500,color=BLUE if i==0 else TEAL,zorder=3)
            ax.text(x,yy,'M' if i==0 else f'W{i}',ha='center',va='center',color='white',fontweight='bold',zorder=4)
            if i:ax.text(x+.09,yy,name,va='center',fontsize=8)
        ax.set_title(f"{r['label']}  {r['short_title']} · {grade_label(r)}\n{r['workers']} workers / {r['threads']} threads / {r['posts']} {'post' if r['posts']==1 else 'posts'}",loc='left',fontsize=11,color=TEAL if r['passed'] else '#A36225')
        ax.set_xlim(-.08,1.3);ax.set_ylim(-1,1);ax.axis('off')
    fig.text(.035,.02,'M = authority. Edges measure delivery volume, not collaboration quality. A worker can finish, be recalled, and finish again without being a new worker.',fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.04,right=.98,top=.91,bottom=.05,hspace=.55,wspace=.22);save(fig,out,'05-team-structure')

    fig,axs=plt.subplots(1,2,figsize=(17,7.8),gridspec_kw={'width_ratios':[2,1]})
    title(fig,'06  Required-test coverage and missing outcomes','Official grades retained · missing/unparsed tests are separated from explicit failures · T06 raw diagnostics recover 72/73 required passes, still a failure')
    requirement_bars(axs[0],rs);requirement_bars(axs[1],rs,True,False)
    axs[0].set_title('All required checks',loc='left',pad=15);axs[1].set_title('Fail-to-pass feature checks',loc='left',pad=15)
    fig.subplots_adjust(left=.26,right=.98,top=.84,bottom=.18,wspace=.23);save(fig,out,'06-verification')

    fig,axs=plt.subplots(1,2,figsize=(17,7.8),gridspec_kw={'width_ratios':[2,1]})
    title(fig,'07  Tool use and recorded errors',f"{s['llm_calls']} model calls · {s['tool_calls']} tool calls · {s['tool_errors']} error-flagged tool results ({s['tool_errors']/s['tool_calls']:.1%}) · tool errors are not task grades")
    y=haxis(axs[0],rs);left=np.zeros(len(rs))
    for (name,tools),color in zip(TOOL_GROUPS.items(),[GRAY,BLUE,ORANGE,TEAL]):
        v=np.array([sum(n for t,n in r['tool_counts'].items() if t in tools) for r in rs]);axs[0].barh(y,v,left=left,color=color,label=name,height=.6);left+=v
    assert all(left[i]==r['tool_calls'] for i,r in enumerate(rs))
    axs[0].set_xlabel('Tool calls');axs[0].set_title('Activity by tool family',loc='left',pad=15);axs[0].legend(loc='upper left',bbox_to_anchor=(0,-.13),ncol=4,frameon=False,fontsize=9)
    outcomes(axs[1],rs,'tool_errors','Error-flagged tool results');axs[1].set_title('Errors by task outcome',loc='left',pad=15);grade_legend(axs[1])
    fig.subplots_adjust(left=.26,right=.98,top=.84,bottom=.18,wspace=.23);save(fig,out,'07-tools')

    fig,axs=plt.subplots(2,1,figsize=(17,10),gridspec_kw={'height_ratios':[4,1]},sharex=True)
    first=min(stamp(r['started_at']) for r in rs);last=max(stamp(r['finished_at']) for r in rs);span=(last-first).total_seconds()/60
    title(fig,'08  Batch timeline and trial overlap',f"{span:.1f} minutes from first retained trial start to last finish · configured trial concurrency 3 · lower panel is agent-phase overlap, including waiting")
    haxis(axs[0],rs);changes=collections.Counter()
    for i,r in enumerate(rs):
        for key,color in zip(PHASES[:-1],PHASE_COLORS[:-1]):
            p=r['phases'][key];xx=(stamp(p['started_at'])-first).total_seconds()/60;axs[0].barh(i,seconds(p)/60,left=xx,color=color,height=.6)
        p=r['phases']['agent_execution'];changes[(stamp(p['started_at'])-first).total_seconds()/60]+=1;changes[(stamp(p['finished_at'])-first).total_seconds()/60]-=1
    xs=[0];ys=[0];current=0
    for xx,d in sorted(changes.items()):current+=d;xs.append(xx);ys.append(current)
    xs.append(span);ys.append(0);axs[1].step(xs,ys,where='post',color=BLUE);axs[1].fill_between(xs,ys,step='post',color=BLUE,alpha=.12)
    axs[0].legend(handles=[Patch(facecolor=c,label=n) for c,n in zip(PHASE_COLORS[:-1],PHASE_NAMES[:-1])],loc='upper left',bbox_to_anchor=(0,1.11),ncol=4,frameon=False,fontsize=9)
    axs[1].set_xlabel('Minutes since first retained trial began');axs[1].set_ylabel('Active trial\nagent phases');axs[1].set_yticks([0,1,2,3]);axs[1].grid(color=GRID);axs[1].set_xlim(0,span+1)
    fig.subplots_adjust(left=.26,right=.98,top=.81,bottom=.1,hspace=.14);save(fig,out,'08-timeline')

    fig,axs=plt.subplots(2,3,figsize=(17,10))
    title(fig,'09  Context against the earlier K2.7-only run','Different task sets: earlier = 10 Python tasks; current = 9 NodeBB JS + 1 OpenLibrary Python · same models/high thinking; this is not a paired model comparison')
    prior=previous['overview'];items=[('Task passes','passed',1,'tasks'),('Model cost','cost_usd',1,'USD'),('Median agent runtime','median_runtime_min',1,'minutes'),('Prompt traffic','prompt_tokens',1e6,'million tokens'),('Model calls','llm_calls',1,'calls'),('Tool calls','tool_calls',1,'calls')]
    for ax,(name,key,scale,unit) in zip(axs.flat,items):
        vals=[prior[key]/scale,s[key]/scale];ax.barh([0,1],vals,color=[BLUE,TEAL],height=.5);ax.set_yticks([0,1],['Earlier 10','Current 10']);ax.invert_yaxis()
        for i,v in enumerate(vals):ax.text(v,i,f"  {'$' if key=='cost_usd' else ''}{v:.2f}" if key in ['cost_usd','median_runtime_min','prompt_tokens'] else f'  {v:.0f}',va='center',fontweight='bold')
        ax.set_xlim(0,max(vals)*1.27);ax.set_title(name,loc='left',pad=12);ax.set_xlabel(unit);ax.grid(axis='x',color=GRID)
    fig.text(.035,.012,'Task/repository mix, verifier behavior and recorded code versions differ. These differences cannot be attributed to difficulty or teamwork alone.',fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.1,right=.97,top=.82,bottom=.1,hspace=.5,wspace=.5);save(fig,out,'09-previous-run-context')


def make_report(rs,groups,s,previous,cases,job,out):
    esc=html.escape
    sections=[('00-overview','Overview'),('01-performance','Performance and phase timing'),('02-difficulty','Difficulty-level comparison'),('03-tokens','Token consumption'),('04-cost','Cost allocation'),('05-team-structure','Team structure'),('06-verification','Verifier outcomes and missing checks'),('07-tools','Tool use and errors'),('08-timeline','Batch timeline'),('09-previous-run-context','Earlier K2.7 run as context')]
    group_rows=''.join(f"<tr><td>{g['band'].title()}</td><td>{g['passed']}/{g['tasks']}</td><td>{g['passed']/g['tasks']:.1%}</td><td>${g['cost_usd']:.2f}</td><td>${g['mean_cost_usd']:.2f}</td><td>{g['median_runtime_min']:.2f}</td></tr>" for g in groups)
    task_rows=''.join(f"<tr><td>{r['label']}</td><td>{esc(r['short_title'])}</td><td>{r['difficulty']}</td><td class=\"{'pass' if r['passed'] else 'fail'}\">{grade_label(r)}</td><td>${r['cost_usd']:.3f}</td><td>{r['runtime_min']:.2f}</td><td>{r['prompt_tokens']/1e6:.2f}M</td><td>{r['verifier_audit']['total']['PASSED']}/{r['verifier_audit']['total']['required']}</td><td>{r['verifier_audit']['counts']['fail_to_pass']['PASSED']}/{r['verifier_audit']['counts']['fail_to_pass']['required']}</td><td>{r['workers']}</td></tr>" for r in rs)
    details=[]
    for r in rs:
        c=cases[r['prefix']];v=r['verifier_audit'];total=v['total'];feature=v['counts']['fail_to_pass'];reg=v['counts']['pass_to_pass']
        errors=''.join(f"<li>{esc(x['name'])}<br><code>{esc(x['message'][:450])}</code></li>" for x in v['raw_failures'][:6])
        if not errors:errors='<li>No individual failed assertion was available in the raw Mocha report.</li>' if not r['passed'] else '<li>No failed required checks.</li>'
        evidence=''.join(f"<li><code>{esc(x['file'])}:{x['line']}</code> — {esc(x['note'])}</li>" for x in r['evidence'])
        details.append(f"""<article id="{r['label']}"><h3>{r['label']} · {esc(r['title'])}</h3><p><b>{grade_label(r)} · {r['difficulty']} · {esc(c['classification'])}</b><br>{esc(c['confidence'])}</p>
<p><b>Observed:</b> {esc(c['observed'])}</p><p><b>Interpretation:</b> {esc(c['interpretation'])}</p><p><b>Workflow:</b> {esc(c['workflow'])}</p><p><b>Next check:</b> {esc(c['next_check'])}</p>
<p class="caption">Required checks: {total['PASSED']} passed, {total['FAILED']} failed, {total['MISSING']} missing. Feature checks {feature['PASSED']}/{feature['required']}; regression checks {reg['PASSED']}/{reg['required']}. Local test-command invocations: {r['test_command_calls']}; port-conflict outputs: {r['port_conflict_outputs']}; model calls: {r['llm_calls']}; tool calls: {r['tool_calls']}; error-flagged tool results: {r['tool_errors']}.</p>
<details><summary>Raw failure examples and source pointers</summary><ul>{errors}</ul><ul>{evidence}</ul><p class="caption">Source paths refer to local records and task definitions. No raw session or credential files are bundled.</p></details><p class="caption">Task <code>{esc(r['task_id'])}</code><br>Trial <code>{esc(r['trial'])}</code></p></article>""")
    prior=previous['overview']
    findings=[
        f"The job completed all 10 trials with 5 passes and 5 zero rewards, zero Pier execution errors and zero automatic retries. Cost was ${s['cost_usd']:.2f}; ${s['failed_task_cost_usd']:.2f} ({s['failed_task_cost_usd']/s['cost_usd']:.1%}) was spent on zero-reward tasks. These are final local grades, not pristine-image regrades.",
        "By UI difficulty band: very hard 3/7, hard 1/2, medium 1/1. The bands come from Scale's 2025 V1 runs of older models. Very hard means none of the historical runs solved the task; available historical attempts vary between 7 and 9. These are not current-model pass probabilities. One task is in official HARD-51: T07, which failed.",
        "Failure causes are mixed. T06 has a concrete pagination-validation edge defect and a parser failure. T01 never produced a completed test report, consistent with its runner deadline. T02 passes every new-feature check but times out in one existing API test. T03 hits the agent deadline and, like T07, has a broad user-suite failure cascade. Do not relabel these unresolved cases as passes.",
        f"Official required-test accounting totals {s['required_passed']}/{s['required_checks']} passes, {s['required_failed']} explicit failures and {s['required_missing']} missing outcomes. The parser's output contains {s['tests_passed']}/{s['tests_reported']} passing records, a different denominator. A task passes only when every required feature and regression check passes.",
        f"Prompt traffic was {s['prompt_tokens']:,} tokens, including {s['cache_read']:,} cache reads ({s['cache_read']/s['prompt_tokens']:.1%}); output was {s['output']:,}. This sums repeated contexts across calls, not unique context. The run used {s['llm_calls']} model calls and {s['tool_calls']} tool calls; {s['tool_errors']} tool results were error-flagged. The two recorded agent errors were T03's aborted operation and T08's engine-overloaded HTTP 429; T08 subsequently passed. The single runtime refusal was the T03 wall-clock limit. There were no compactions.",
        f"The teams used 10 authorities and {s['workers']} distinct workers, with {s['threads']} threads and {s['posts']} posts. Authorities accounted for ${s['authority_cost_usd']:.2f} ({s['authority_cost_usd']/s['cost_usd']:.1%}) of model cost; workers accounted for the remainder. Both passed and failed tasks used 3–5 workers, so worker count alone does not separate outcomes. T07 generated the most posts (9) and local test-command invocations (71) but failed, while the least costly pass T10 used three workers and six test-command invocations. These counts describe activity, not productive progress.",
        f"T08 was the most expensive successful task (${max(rs,key=lambda r:r['cost_usd'])['cost_usd']:.2f}, {max(rs,key=lambda r:r['cost_usd'])['runtime_min']:.2f} min), accounting for {max(r['cost_usd'] for r in rs)/s['cost_usd']:.1%} of batch cost. T10 was the cheapest (${min(r['cost_usd'] for r in rs):.2f}, {min(r['runtime_min'] for r in rs):.2f} min). Success did not imply low effort.",
        f"The earlier K2.7-only run passed 10/10 at ${prior['cost_usd']:.2f}; this one passed 5/10 at ${s['cost_usd']:.2f}. Cost increased {s['cost_usd']/prior['cost_usd']:.2f}× and prompt traffic {s['prompt_tokens']/prior['prompt_tokens']:.2f}×. They ran different tasks: the earlier set was all Python; this set is nine NodeBB JavaScript tasks plus one OpenLibrary Python task. This does not measure a change in model quality or isolate the effect of difficulty.",
    ]
    limitations=[
        "No trial, grader or model was rerun. Diagnostic JSON decoding reads saved logs only; official result.json, output.json and reward files are unchanged. T06's diagnostic 72/73 required passes still contain a failed required test and are not an adjusted task score.",
        "Root-cause confidence varies. Assertions and parser reproduction support T06's diagnosis. T02's timeout cause and T03/T07's shared weak-password/user-fixture cascade cannot be isolated from stored traces alone. T01's fallback report supports incomplete verification; the exact test-process termination status was not retained in its output.",
        "No final source patch is archived in the trial artifacts (only a manifest). Code review here uses recorded edits, git-diff tool outputs, requirement text and verifier logs. A complete replayable patch and baseline/gold control runs are needed to prove code-versus-environment attribution.",
        "Local Pier runs use an offline verifier adaptation and the agent's shared environment. The official V2 protocol calls for pristine-image patch replay. Dirty dependency caches, generated files, leftover processes and runtime-version differences can influence in-place grading. These observations do not assert that any particular unverified task would pass under replay.",
        "Required tests, raw Mocha stats and parsed output are distinct. Mocha hook failures can add failure records beyond its test count; duplicate names can collapse in the parser. Missing required names are counted separately, never silently treated as explicit assertion failures. T01 has no usable final report; T06's nested error object breaks a regex parser.",
        "Difficulty groups have only 7, 2 and 1 selected tasks, with repository/language confounding. No statistical or causal difficulty effect is inferred. No matched single-agent control or repeated trials establish that team structure caused success or failure.",
        "Model cost is runtime usage accounting, possibly based on model-table prices, not a provider invoice. It excludes host/Docker compute. Time plots separate agent runtime from setup and verification; overlap is not CPU utilization or simultaneous model-request count.",
        "Forum arrows reconstruct briefs, finish reports and delivered posts, excluding read-thread and filesystem communication. Test-command counts are invocations in the trace, not independent complete test suites. Port-collision and timeout messages are observed symptoms; their causal influence on final grades is not proven.",
        "Input hashes and raw-count reconciliation are recorded for reproducibility. Exported data excludes raw prompts, tool arguments, session bodies and credentials. All source run artifacts were read without modification.",
    ]
    css=f"""*{{box-sizing:border-box}}body{{margin:0;background:#F5F7FA;color:{INK};font:16px/1.65 system-ui,sans-serif}}main{{max-width:1480px;margin:auto;padding:42px 30px}}header{{border-bottom:2px solid {INK};padding-bottom:22px}}h1{{font-size:36px;line-height:1.2;letter-spacing:-1px}}h2{{font-size:25px}}h3{{font-size:21px}}a{{color:{BLUE}}}.caption,.muted{{color:{MUTED}}}.caption{{font-size:14px}}section{{margin-top:44px}}nav{{display:flex;gap:10px 22px;flex-wrap:wrap}}.tablewrap{{overflow:auto}}table{{width:100%;border-collapse:collapse;background:white;font-size:13px}}th,td{{padding:11px 9px;border-bottom:1px solid {GRID};text-align:right;white-space:nowrap}}th{{background:#EDF2F8}}th:nth-child(-n+2),td:nth-child(-n+2){{text-align:left}}.pass{{color:#087268;font-weight:700}}.fail{{color:#9A541C;font-weight:700}}.figure{{background:white;border:1px solid {GRID};padding:8px}}.figure svg{{width:100%;height:auto;display:block}}.note{{border-left:3px solid {ORANGE};padding-left:18px}}li{{margin:12px 0}}article{{background:white;border:1px solid {GRID};padding:22px;margin:18px 0}}details{{padding:14px;background:#F5F7FA}}summary{{cursor:pointer;font-weight:600}}code,pre{{font-size:12px;overflow-wrap:anywhere}}pre{{white-space:pre-wrap}}@media(max-width:720px){{main{{padding:24px 12px}}h1{{font-size:28px}}article{{padding:14px}}}}"""
    content=f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Decorum — mixed-difficulty K2.7 run analysis</title><style>{css}</style></head><body><main><header><p class="muted">DECORUM · SWE-BENCH PRO V2 · COMPLETED RUN ANALYSIS</p><h1>Five passes; five failures with different causes</h1><p>Kimi K2.7-code authority and workers, both high thinking. Base-0; 3–6 workers, at most 4 live; $10 and 48 agent minutes per task; three trials in parallel.</p><p class="muted">Job <code>{esc(job.name)}</code></p><nav><a href="#findings">Findings</a><a href="#difficulty">Difficulty</a><a href="#tasks">Task results</a><a href="#cases">Why each task passed or failed</a><a href="#charts">Figures</a><a href="#next">Next actions</a><a href="#method">Method and limits</a><a href="#data">Downloads</a></nav></header>
<p class="note">Official score: 5/10. Complete execution is not the same as passing verification: every trial finished, but zero rewards include a validation defect, timeout/cascade cases and missing parsed results. No grades were changed and no reruns were launched.</p>
<section id="findings"><h2>What the run shows</h2><ul>{''.join('<li>'+esc(x)+'</li>' for x in findings)}</ul></section>
<section id="difficulty"><h2>Outcomes by UI difficulty band</h2><div class="tablewrap"><table><thead><tr><th>Band</th><th>Passed</th><th>Rate</th><th>Total model cost</th><th>Mean cost / task</th><th>Median agent min</th></tr></thead><tbody>{group_rows}</tbody></table></div><p class="caption">Historical older-model V1 bands, not official V2 HARD-51 membership or current K2.7 pass probabilities. Very hard tasks passed: T05, T08, T09. Hard passed: T04. Medium passed: T10. T07 is the only HARD-51 task. The medium group is also the only Python/OpenLibrary task.</p></section>
<section id="tasks"><h2>Per-task results</h2><div class="tablewrap"><table><thead><tr><th>ID</th><th>Task</th><th>Band</th><th>Grade</th><th>Model cost</th><th>Agent min</th><th>Prompt</th><th>Required passed</th><th>Feature passed</th><th>Workers</th></tr></thead><tbody>{task_rows}</tbody></table></div><p class="caption">Required checks = union of fail-to-pass feature checks and pass-to-pass regression checks. T06 has 0 official parsed checks but its raw JSON exposes 72/73 required passes; that is diagnostic evidence, not a revised grade.</p></section>
<section id="cases"><h2>Why each task passed or failed</h2><p>“Observed” summarizes saved evidence; “Interpretation” distinguishes causal hypotheses from confirmed behavior. Passing explanations connect recorded implementation and verification to graded requirements, without claiming that the workflow alone caused success.</p>{''.join(details)}</section>
<section id="charts"><h2>Analysis figures</h2></section>
{''.join(f'<section id="{name}"><h2>{label}</h2><div class="figure">{inline_svg(out/(name+".svg"))}</div><p class="caption"><a href="{name}.png">PNG</a> · <a href="{name}.svg">SVG</a></p></section>' for name,label in sections)}
<section id="next"><h2>Prioritized follow-up</h2><ol><li>Preserve the official 5/10 and these immutable artifacts. Recover replayable patches before modifying environments.</li><li>Fix T06's zero-start pagination case and qualify parser decoding on the saved nested-error JSON separately. Both defects matter; fixing parsing alone does not solve the task.</li><li>Investigate T01's combined verifier deadline and T02's exact 8-second confirmation test using clean baseline/gold controls before treating them as feature-code failures.</li><li>For T03/T07, establish a healthy unchanged user suite, pin the Node/dependency stack, serialize tests sharing a Redis database/port, and run complete integration coverage. Then regrade the submitted patches on pristine images.</li><li>Use T04/T05/T08/T09/T10 as passing controls. T08 deserves cost review; T09 provides a concrete example of authority feedback catching an edge case before final grading.</li><li>Compare team versus single-agent runs on the same preselected task IDs and fixed limits. Repeating the hard mix is more informative than comparing its score directly with the earlier Python-only set.</li></ol><p class="caption">These are recommendations; this analysis performed none of these mutations or benchmark executions.</p></section>
<section id="method"><h2>Method and limitations</h2><ul>{''.join('<li>'+esc(x)+'</li>' for x in limitations)}</ul><p>Session model-call/token totals reconcile with per-agent usage, runtime summaries and job totals. Recorded tools reconcile with transcript tool calls. Every original parser was rerun against its saved stdout/stderr and matched the saved output map. Raw JSON decoding was performed independently to expose reporting failures; it does not execute task tests.</p></section>
<section id="data"><h2>Data and reproduction</h2><p><a href="charts.zip">All 10 figures (PNG + SVG)</a> · <a href="tasks.csv">Task metrics</a> · <a href="difficulty.csv">Difficulty aggregates</a> · <a href="agents.csv">Agent usage</a> · <a href="tools.csv">Tool metrics</a> · <a href="required-tests.csv">Every required test and status</a> · <a href="verifier-audit.json">Verifier diagnostic details</a> · <a href="case-findings.json">Reviewed case interpretations</a> · <a href="analysis.json">Structured analysis</a> · <a href="provenance.json">Input hashes</a></p><p>Earlier context: <a href="../swebenchpro-k27-both-20261028/report.html">Earlier K2.7-only report</a> · <a href="../swebenchpro-task-difficulty-20261028/report.html">Difficulty and published-baseline research</a>.</p><pre><code>python base_forum/scripts/analyze_mixed_run.py {esc(str(job))} --out {esc(str(out))}</code></pre><p class="caption">Requires matplotlib and numpy; reviewed case-findings.json is an input retained in this output directory.</p></section></main></body></html>"""
    (out/'report.html').write_text(content)
    return findings,limitations


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('job',type=Path);p.add_argument('--out',type=Path,required=True);args=p.parse_args()
    out=args.out;out.mkdir(parents=True,exist_ok=True);cases=read(out/'case-findings.json')
    rs,agents,tools,edges,manifest,cfg=load_job(args.job,None)
    def used(path):manifest[str(path.resolve())]=hashlib.sha256(path.read_bytes()).hexdigest()
    catalog_path=Path('base_forum/tasks/catalog/swebenchpro.json');used(catalog_path);used(out/'case-findings.json')
    cat={t['id']:t for t in read(catalog_path)['tasks']};required_rows=[]
    for r in rs:
        item=cat[r['task_id']];r.update(difficulty=item['band'],historical_solve_rate=item['solve'],historical_attempts=item['attempts'],hard51=item['hard51'],short_title=cases[r['prefix']]['short'])
        r['axis_label']=f"{r['label']}  {r['repo']} · {r['short_title']}"
        trial=args.job/r['trial'];task_path=Path(read(trial/'config.json')['task']['path']);used(trial/'config.json')
        r['verifier_audit']=audit_verifier(trial,task_path,used)
        ts=extract_tools(trial,used);r['test_command_calls']=sum(t['tool']=='bash' and any(x in t['command'] for x in ['mocha','pytest','npm test']) for t in ts)
        r['port_conflict_outputs']=sum('EADDRINUSE' in t['result'] for t in ts)
        r['test_timeout_outputs']=sum(bool(re.search(r'Timeout of \d+ms exceeded',t['result'])) for t in ts)
        r['zero_test_outputs']=sum(bool(re.search(r'\b0 passing\b',t['result'])) for t in ts if t['tool']=='bash' and 'mocha' in t['command'])
        r['observed_edit_paths']=sorted({t['path'].removeprefix('/app/') for t in ts if t['tool'] in ['edit','write'] and t.get('path') and not t['path'].startswith('/tmp/')})
        r['evidence']=[]
        summary=trial/'verifier/test-stdout.txt'
        for lineno,line in enumerate(summary.read_text().splitlines(),1):
            if any(x in line for x in ['Required tests:','RESULT:','Failed to decode JSON']):r['evidence'].append(dict(file=str(summary),line=lineno,note=line[:200]))
        for path,note in [(trial/'verifier/run-script-stdout.txt','Saved raw test-process output'),(task_path/'tests/config.json','Exact required feature and regression test names'),(task_path/'instruction.md','Task requirements')]:
            r['evidence'].append(dict(file=str(path),line=1,note=note))
        for t in [t for t in ts if t['tool']=='edit'][-2:]:r['evidence'].append(dict(file=t['source'],line=t['line'],note='Recorded edit to '+str(t['path'])))
        for x in r['verifier_audit']['required']:required_rows.append(dict(task=r['label'],task_id=r['task_id'],**x))
    previous_path=Path('base_forum/analysis/swebenchpro-k27-both-20261028/analysis.json');previous=read(previous_path);used(previous_path)
    sums={k:sum(r[k] for r in rs) for k in METRICS}
    sums.update(tasks=len(rs),passed=sum(r['passed'] for r in rs),median_runtime_min=statistics.median(r['runtime_min'] for r in rs),
                mean_runtime_min=statistics.mean(r['runtime_min'] for r in rs),passed_task_cost_usd=sum(r['cost_usd'] for r in rs if r['passed']),
                failed_task_cost_usd=sum(r['cost_usd'] for r in rs if not r['passed']),
                required_checks=len(required_rows),required_passed=sum(x['status']=='PASSED' for x in required_rows),
                required_failed=sum(x['status']=='FAILED' for x in required_rows),required_missing=sum(x['status']=='MISSING' for x in required_rows),
                cost_per_pass_usd=sums['cost_usd']/sum(r['passed'] for r in rs),
                authority_cost_usd=sum(r['role_usage']['authority']['costUsd'] for r in rs),
                retained_trial_span_min=(max(stamp(r['finished_at']) for r in rs)-min(stamp(r['started_at']) for r in rs)).total_seconds()/60)
    groups=[]
    for band in BANDS:
        selected=[r for r in rs if r['difficulty']==band]
        groups.append(dict(band=band,tasks=len(selected),passed=sum(r['passed'] for r in selected),
                           cost_usd=sum(r['cost_usd'] for r in selected),mean_cost_usd=statistics.mean(r['cost_usd'] for r in selected),
                           median_runtime_min=statistics.median(r['runtime_min'] for r in selected),
                           prompt_tokens=sum(r['prompt_tokens'] for r in selected)))
    assert sums['passed']==5 and sums['tasks']==10
    figures(rs,groups,sums,previous,out);findings,limits=make_report(rs,groups,sums,previous,cases,args.job,out)
    scalar_keys=[k for k,v in rs[0].items() if not isinstance(v,(dict,list))]
    write_csv(out/'tasks.csv',[{k:r[k] for k in scalar_keys} for r in rs]);write_csv(out/'agents.csv',agents);write_csv(out/'tools.csv',tools);write_csv(out/'forum-deliveries.csv',edges);write_csv(out/'difficulty.csv',groups);write_csv(out/'required-tests.csv',required_rows)
    (out/'verifier-audit.json').write_text(json.dumps({r['label']:r['verifier_audit'] for r in rs},indent=2)+'\n')
    (out/'analysis.json').write_text(json.dumps(dict(job=str(args.job),overview=sums,difficulty=groups,tasks=rs,agents=agents,findings=findings,limitations=limits),indent=2)+'\n')
    generators=[Path(__file__),Path('base_forum/scripts/analyze_job.py')]
    (out/'provenance.json').write_text(json.dumps(dict(source_sha256=manifest,generator_sha256={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in generators},matplotlib=matplotlib.__version__,numpy=np.__version__),indent=2)+'\n')
    with zipfile.ZipFile(out/'charts.zip','w',zipfile.ZIP_DEFLATED) as z:
        for path in sorted([*out.glob('*.png'),*out.glob('*.svg')]):z.write(path,path.name)
    assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==d for p,d in manifest.items())
    print(json.dumps(dict(report=str(out/'report.html'),overview=sums,difficulty=groups),indent=2))


if __name__=='__main__':main()

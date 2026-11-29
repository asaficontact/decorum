#!/usr/bin/env python3
"""Build the task difficulty / published-baseline report from pinned public references and local results.

Requires matplotlib and numpy. Reads benchmark and job sources only; writes exclusively to --out.
The sources directory contains numeric reference snapshots and URLs reviewed on 2026-10-28.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import html
import json
import statistics
import tomllib
import zipfile
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap
from matplotlib.patches import Patch
import numpy as np

from analyze_job import BLUE, TEAL, ORANGE, INK, MUTED, GRID, setup_style, heading, save, inline_svg, write_csv


TASK_NOTES = {
    "83fb24b9": "Localized option plumbing; preserve iptables argument ordering and supported protocols.",
    "12734fa2": "Localized serialization / exception propagation; preserve existing YAML type handling.",
    "106909db": "More edge-sensitive: MIME payload encoding, header ordering and unchanged default output.",
    "cd9c4eb5": "Localized platform parsing; exact prefixes, missing-file behavior and string normalization.",
    "43f9e7e0": "Behavioral matching change: Wikisource identity must prevent fallback matching.",
    "6afdb09d": "Moderate type / CLI edge cases: Path, required / optional lists, async return values.",
    "2abe28b4": "Localized metadata extraction, deduplication and preservation through cleanup.",
    "fea33d60": "Narrow runtime-version gate with explicit bounds and build/runtime distinction.",
    "0b621cb0": "Narrow error formatting with platform-specific and detached-process preservation.",
    "96b99780": "Localized parser work with several invalid-input and unit-order edge cases.",
}


def read(path):
    return json.loads(path.read_text())


def patch_size(path):
    lines = path.read_text().splitlines()
    additions = sum(l.startswith("+") and not l.startswith("+++") for l in lines)
    deletions = sum(l.startswith("-") and not l.startswith("---") for l in lines)
    files = sum(l.startswith("diff --git ") for l in lines)
    return dict(additions=additions, deletions=deletions, changed_lines=additions+deletions, files=files)


def figures(rows, stats, out):
    setup_style()
    fig, axs = plt.subplots(1, 2, figsize=(17, 7.5), gridspec_kw={"width_ratios": [2.3, 1]})
    heading(fig, "01  Difficulty evidence for the selected ten tasks",
            "All ten metadata labels: medium · none in official HARD-51 · reference-patch size is a scope proxy, not a difficulty score")
    y = np.arange(len(rows))
    for key, color, label, left in [("gold_additions", BLUE, "Added lines", np.zeros(len(rows))),
                                  ("gold_deletions", ORANGE, "Deleted lines", np.array([r['gold_additions'] for r in rows]))]:
        axs[0].barh(y, [r[key] for r in rows], left=left, height=.6, color=color, label=label)
    for i, r in enumerate(rows):
        axs[0].text(r['gold_changed_lines']+1, i, f"{r['gold_changed_lines']} lines / {r['gold_files']} files", va='center', fontsize=9)
    axs[0].set_yticks(y,[r['label']+'  '+r['repo']+' · '+r['short_title'] for r in rows])
    axs[0].invert_yaxis();axs[0].grid(axis='x',color=GRID)
    axs[0].set_xlim(0,max(r['gold_changed_lines'] for r in rows)*1.7)
    axs[0].set_title('Reference patch footprint',loc='left',pad=15)
    axs[0].set_xlabel('Added + deleted diff lines, including docs / changelogs')
    axs[0].legend(loc='upper left',bbox_to_anchor=(0,-.13),ncol=2,frameon=False)
    vals=[stats['selected']['median_changed_lines'],stats['python_v2']['median_changed_lines'],stats['all_v2']['median_changed_lines']]
    axs[1].barh([0,1,2],vals,color=[TEAL,'#ABB4C3',BLUE],height=.5)
    axs[1].set_yticks([0,1,2],['Selected 10','V2 Python (237)','All V2 (642)']);axs[1].invert_yaxis()
    for i,v in enumerate(vals):axs[1].text(v+1,i,f'{v:.0f}',va='center',fontweight='bold')
    axs[1].set_xlim(0,max(vals)*1.22);axs[1].grid(axis='x',color=GRID)
    axs[1].set_title('Median reference-patch size',loc='left',pad=15)
    axs[1].set_xlabel('Changed diff lines')
    fig.text(.035,.018,'Counts come from the published V2 reference patches, verified against pinned GitHub blob hashes. A small patch can still require careful reasoning.',fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.25,right=.97,top=.84,bottom=.17,wspace=.52)
    save(fig,out,'01-difficulty')

    fig,ax=plt.subplots(figsize=(17,8.5))
    heading(fig,'02  What is known for these exact ten task IDs',
            'Historical V1 models are different models / task versions · gray modern-public cells mean unverified, not failed')
    data=np.array([[r['kimi_k2_v1_2025'],r['sonnet45_v1_2025'],r['gpt5_v1_2025'],-1,-1,r['our_k3_reward'],r['our_k27_reward']] for r in rows])
    ax.imshow(data,cmap=ListedColormap(['#E2E8EF','#F2CCAB','#91CFC9']),vmin=-1,vmax=1,aspect='auto')
    ax.set_yticks(np.arange(len(rows)),[r['label']+'  '+r['repo']+' · '+r['short_title'] for r in rows])
    ax.set_xticks(np.arange(7),['Kimi K2\n2025 / V1','Sonnet 4.5\n2025 / V1','GPT-5\n2025 / V1','Published\nK2.7 / V2','Published\nK3 / V2','Our K3 + K2.7\nV2 local','Our K2.7 both\nV2 local'],fontsize=9)
    ax.tick_params(length=0,pad=10)
    for i in range(len(rows)):
        for j in range(7):
            ax.text(j,i,'?' if data[i,j]<0 else 'PASS' if data[i,j] else 'FAIL',ha='center',va='center',fontsize=10,fontweight='bold',color=MUTED if data[i,j]<0 else INK)
    for xx in [2.5,4.5]:ax.axvline(xx,color='white',linewidth=5)
    for yy in np.arange(.5,9.5):ax.axhline(yy,color='white',linewidth=1)
    ax.legend(handles=[Patch(facecolor='#91CFC9',label='Observed pass'),Patch(facecolor='#F2CCAB',label='Observed fail'),Patch(facecolor='#E2E8EF',label='No exact modern public grade located')],loc='upper left',bbox_to_anchor=(0,-.15),ncol=3,frameon=False,fontsize=9)
    fig.text(.035,.015,'Our columns are final retained Pier grades. The K3 team includes the successful FnToCLI rerun; neither team has a pristine-image regrade here.',fontsize=9,color=MUTED)
    fig.subplots_adjust(left=.25,right=.98,top=.82,bottom=.20)
    save(fig,out,'02-exact-task-evidence')


def build_report(rows, stats, refs, old, new, out):
    esc=html.escape;urls=refs['urls']
    def link(key,label):return f'<a href="{esc(urls[key],quote=True)}">{esc(label)}</a>'
    task_rows=''.join(f"<tr><td>{r['label']}</td><td>{esc(r['repo'])}<br>{esc(r['short_title'])}</td><td>medium</td><td>No</td><td>{r['gold_changed_lines']} / {r['gold_files']}</td><td>{r['historical_passes']}/3</td><td>Unverified</td><td>Unverified</td><td>PASS</td><td>PASS</td></tr>" for r in rows)
    source_base=f"https://github.com/scaleapi/SWE-bench_Pro-os/blob/{stats['public_commit']}/v2/tasks/"
    notes=''.join(f"<details><summary>{r['label']} · {esc(r['repo'])} · {esc(r['short_title'])}</summary><p>{esc(r['scope_assessment'])}</p><p>Reference: {r['gold_additions']} added + {r['gold_deletions']} deleted lines across {r['gold_files']} files. Historical V1: K2 {'pass' if r['kimi_k2_v1_2025'] else 'fail'}, Sonnet 4.5 {'pass' if r['sonnet45_v1_2025'] else 'fail'}, GPT-5 {'pass' if r['gpt5_v1_2025'] else 'fail'}. Our agent runtimes: {r['our_k3_runtime_min']:.2f} / {r['our_k27_runtime_min']:.2f} minutes (K3-team / K2.7-team).</p><p><a href=\"{source_base+r['task_id']}/task.toml\">Official metadata</a> · <a href=\"{source_base+r['task_id']}/instruction.md\">Task specification</a> · <a href=\"{source_base+r['task_id']}/solution/gold_patch.diff\">Reference patch</a></p><code>{esc(r['task_id'])}</code></details>" for r in rows)
    v1_base=f"https://github.com/scaleapi/SWE-bench_Pro-os/blob/{stats['public_commit']}/traj/"
    historical_sources=' · '.join(f'<a href="{v1_base+name}/eval_results.json">{label}</a>' for name,label in [('kimi-k2-instruct-10132025','Kimi K2'),('claude-45sonnet-10132025','Sonnet 4.5'),('gpt-5-250-turns-10132025','GPT-5')])
    headline='The ten passes are real local results; the published exact-task comparison is incomplete.'
    findings=[
        "Our two configurations each have 10/10 final retained passes. Published aggregate rates do not reveal whether a model passed these exact ten IDs. No public K2.7 or K3 task-level grade for these ten was located in the sources checked.",
        "The selection is relatively small in implementation scope: all ten are Python tasks in three repositories, with 22–30 changed reference-patch lines each. The median is 25 lines / 2 files, versus 89 lines / 4 files across V2 and 69 lines / 3 files across V2's 237 Python tasks. Patch size measures scope, not reasoning difficulty.",
        "All ten task metadata files say medium, but so do all 642 V2 task files. This is a uniform packaging label, not a calibrated ranking. None of the selected IDs is in the official HARD-51 list. Absence from HARD-51 alone does not prove that K3 passed a task.",
        "The older reference columns in our task list are Kimi K2, Sonnet 4.5 and GPT-5 on V1 in 2025. They are not Kimi K2.7 or K3 baselines. Those runs solved 4/10, 8/10 and 6/10 respectively; the values were checked against the pinned published JSONs.",
    ]
    css=f"""*{{box-sizing:border-box}}body{{margin:0;background:#F5F7FA;color:{INK};font:16px/1.65 system-ui,sans-serif}}main{{max-width:1450px;margin:auto;padding:42px 30px}}header{{border-bottom:2px solid {INK};padding-bottom:24px}}h1{{font-size:36px;line-height:1.2;letter-spacing:-1px}}h2{{font-size:25px}}a{{color:{BLUE};text-underline-offset:3px}}nav{{display:flex;flex-wrap:wrap;gap:10px 22px}}section{{margin-top:42px}}.muted,.caption{{color:{MUTED}}}.caption{{font-size:14px}}.note{{border-left:3px solid {ORANGE};padding-left:18px}}.tablewrap{{overflow:auto}}table{{width:100%;border-collapse:collapse;background:white;font-size:13px}}th,td{{padding:12px 10px;border-bottom:1px solid {GRID};text-align:left;vertical-align:top}}th{{background:#EDF2F8}}.tasktable th,.tasktable td{{white-space:nowrap}}.figure{{background:white;border:1px solid {GRID};padding:8px}}.figure svg{{display:block;width:100%;height:auto}}li{{margin:12px 0}}details{{background:white;border:1px solid {GRID};padding:15px;margin:12px 0}}summary{{cursor:pointer;font-weight:650}}code{{font-size:12px;overflow-wrap:anywhere}}@media(max-width:700px){{main{{padding:24px 12px}}h1{{font-size:28px}}}}"""
    content=f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Decorum — task difficulty and published Kimi baselines</title><style>{css}</style></head><body><main>
<header><p class="muted">DECORUM · RESEARCHED 28 OCTOBER 2026</p><h1>Task difficulty and published Kimi baselines</h1><p>{headline}</p><nav><a href="#answer">Direct answer</a><a href="#difficulty">Difficulty</a><a href="#published">Published scores</a><a href="#tasks">Exact tasks</a><a href="#interpretation">Interpretation</a><a href="#sources">Sources and data</a></nav></header>
<section id="answer"><h2>Did the published models also pass these ten?</h2><div class="tablewrap"><table><thead><tr><th>System</th><th>Evidence for the exact ten</th><th>Conclusion</th></tr></thead><tbody>
<tr><td>Our K3 authority + K2.7 workers</td><td>Ten stored local trial grades</td><td><b>Yes: 10/10 final retained passes</b></td></tr>
<tr><td>Our K2.7 authority + K2.7 workers</td><td>Ten stored local trial grades</td><td><b>Yes: 10/10 passes</b></td></tr>
<tr><td>Published Kimi K3</td><td>V2 aggregate rates; no exact-ten grade table located</td><td><b>Unverified for these ten; do not infer pass or fail</b></td></tr>
<tr><td>Published Kimi K2.7 Code</td><td>Third-party V1 aggregate; no V2 entry or exact-ten grades located</td><td><b>Unverified for these ten</b></td></tr>
<tr><td>Historical Kimi K2 (2025)</td><td>Exact IDs in Scale's V1 evaluation JSON</td><td><b>No: 4/10 passed</b>; different model and task version</td></tr>
</tbody></table></div><p class="note">Unknown is not a failed grade. A benchmark-wide percentage cannot identify the outcomes of a chosen subset. The current public V2 rate is also very different from older SWE-bench Pro / SWE-bench Verified numbers.</p></section>
<section id="difficulty"><h2>How difficult is this selection?</h2><ul>{''.join('<li>'+esc(s)+'</li>' for s in findings[1:])}</ul>
<p>My assessment: this is a useful regression and cost-comparison suite of localized fixes and features. It provides limited evidence about the hardest long-horizon work. MIME encoding, CLI typing and edition matching still have meaningful edge cases; calling every task “easy” would overstate the available evidence. This assessment is an inference from scope, specifications, local effort and the published hard-subset membership, not an official difficulty score.</p>
<p>Membership source: {link('hard_ids','official HARD-51 IDs')}. Metadata and gold-patch counts were calculated from all 642 task directories and matched to the pinned public GitHub blobs. Historical grades: {historical_sources}.</p>
<div class="figure">{inline_svg(out/'01-difficulty.svg')}</div><p class="caption"><a href="01-difficulty.png">PNG</a> · <a href="01-difficulty.svg">SVG</a>. Reference-patch counts include documentation and changelogs; no human-hours estimate is inferred.</p></section>
<section id="published"><h2>What is actually reported for K2.7 and K3?</h2><div class="tablewrap"><table><thead><tr><th>Model / source</th><th>Benchmark scope</th><th>Harness / effort</th><th>Reported score</th><th>Relevance</th></tr></thead><tbody>
<tr><td>K3 · {link('v2_full','current Scale leaderboard')}</td><td>V2 full, 642 tasks</td><td>mini-swe-agent / max</td><td><b>97.7%</b></td><td>Same benchmark version; different task count and system</td></tr>
<tr><td>K3 · {link('v2_hard','current Scale HARD board')}</td><td>V2 HARD-51</td><td>mini-swe-agent / max</td><td><b>88.2%</b></td><td>None of our ten tasks belongs to this subset</td></tr>
<tr><td>K3 · {link('v2_paper','V2 paper, Table 2')}</td><td>V2 full, 642 tasks</td><td>mini-swe-agent / max</td><td><b>97.5%</b></td><td>Published source differs by 0.2 points from live board</td></tr>
<tr><td>K2.7 Code, unmodified · {link('k27_third_party','Surge AI paper')}</td><td>V1 public, 731 tasks</td><td>mini-swe-agent / maximum effort</td><td><b>60.1%</b></td><td>Third-party measured baseline; not a V2 score</td></tr>
<tr><td>K2.7 Code + Surge RL · same paper</td><td>V1 public, 731 tasks</td><td>mini-swe-agent / maximum effort</td><td><b>64.8%</b></td><td>Different post-trained checkpoint; not the model we ran</td></tr>
<tr><td>K2.7 Code · official V2</td><td>V2 full / HARD-51</td><td>—</td><td><b>No entry found</b></td><td>Do not substitute the V1 number or older K2 / K2.6 scores</td></tr>
</tbody></table></div>
<p class="caption">The {link('scale_blog','Scale release blog')} gives K3 as 627/642 (97.7%), while Table 2 of the paper says 97.5%. Both label mini-swe-agent / max. The task grades needed to resolve that discrepancy were not located. The paper's separate harness study reports Pi 96.0% and OpenCode 97.7%; Appendix B says those study runs were graded in place, so they should be kept separate from the main fresh-container protocol.</p>
<p>Moonshot's {link('k27_model_card','K2.7 Code model card')} does not supply a SWE-bench Pro score in the text checked. The 60.1% value above is a published external measurement, not a Moonshot claim. Its denominator is 731 V1 tasks; our 10/10 on V2 is not a 39.9-point improvement against that study.</p></section>
<section id="tasks"><h2>Task-by-task evidence</h2><p class="caption">“Historical passes” counts three particular V1 runs, not a pass probability. K2 is the 2025 K2 model, not K2.7. Both local columns are V2 results.</p>
<div class="tablewrap"><table class="tasktable"><thead><tr><th>ID</th><th>Task</th><th>Metadata</th><th>HARD-51</th><th>Gold lines / files</th><th>V1 passes / 3</th><th>Published K2.7 V2</th><th>Published K3 V2</th><th>Our K3 team</th><th>Our K2.7 team</th></tr></thead><tbody>{task_rows}</tbody></table></div>
<div class="figure">{inline_svg(out/'02-exact-task-evidence.svg')}</div><p class="caption"><a href="02-exact-task-evidence.png">PNG</a> · <a href="02-exact-task-evidence.svg">SVG</a></p>
{notes}</section>
<section id="interpretation"><h2>How our results compare</h2><p>Both team configurations achieved every final local grade at reported model costs of ${old['overview']['cost_usd']:.2f} and ${new['overview']['cost_usd']:.2f}. That establishes successful completion on this selected suite in our harness. It does not establish that the team solved tasks that published K3 or K2.7 runs failed, because those exact grades are unavailable.</p>
<p>K3's published V2 full-set rate is already close to 100%; a perfect small subset is compatible with that. Our suite covers only 10/642 tasks (1.56%), three of eleven repositories, one language, and zero HARD-51 problems. The most expensive task in both local runs was T05, Wikisource matching; this is an observed local effort signal, not a population difficulty estimate.</p>
<p>Comparability also depends on evaluation. Our original K3-authority run includes a successful FnToCLI retry after an installer repair; its final 10/10 is not first-attempt 10/10. Our K2.7 authority used high thinking while K3 used max. Workers were K2.7/high in both; these are multi-agent systems, whereas the cited mini-swe-agent runs are separate systems.</p>
<p>The official {link('v2_protocol','V2 protocol')} calls for fresh-image grading of the captured patch. Our stored results were graded locally in the agent's environment with an offline-verifier adaptation; this analysis performs no pristine-image replay. The local passes are therefore not interchangeable with locked-protocol scores.</p>
<p>To test whether the team approach adds value, first regrade these captured patches on pristine official images, then run matched single-agent controls on the same IDs with fixed effort, limits and retry policy. Add HARD-51 or a preselected stratified V2 sample and repeat trials. These are proposed next experiments; this report launches no jobs.</p></section>
<section id="sources"><h2>Search coverage, sources and reproducibility</h2><p>The exact-ten search covered the current V2 boards, release blog and paper, the complete pinned public repository tree, release assets, the Hugging Face dataset files, the linked public Docent collection, the vendor card, and the Surge paper. The linked Docent collection exposes fourteen historical model labels; none is K2.7 or K3. Its “v3” title is a trajectory-collection name, not proof that it contains benchmark V2 runs. The dataset files contain tasks, not model grades. The inspected GitHub release assets contain the task archive and checksums.</p>
<p>Although release text says per-task grades are released, I could not locate the modern model grade files in those inspected resources. This is a bounded availability finding as of 28 October 2026, not a claim that no such file exists anywhere. No missing grade is counted as a failure.</p>
<p>{link('v2_full','V2 full leaderboard')} · {link('v2_hard','V2 Hard leaderboard')} · {link('v2_paper','Scale paper')} · {link('scale_blog','Scale blog')} · {link('k27_third_party','Surge paper')} · {link('k27_model_card','Moonshot card')} · {link('docent','Linked public trajectories')} · {link('hf_files','Dataset files')} · {link('release_assets','Release assets')}</p>
<p><a href="task-difficulty.csv">Task evidence CSV</a> · <a href="benchmark-patch-scope.csv">All 642 patch-scope metrics</a> · <a href="analysis.json">Structured report data</a> · <a href="provenance.json">Hashes / verification</a> · <a href="sources/published-reference.json">Published numeric references and URLs</a> · <a href="charts.zip">Figures ZIP</a></p>
<p>Previous reports: <a href="../swebenchpro-k3-vs-k27-20261028/report.html">Run comparison</a> · <a href="../swebenchpro-k27-both-20261028/report.html">K2.7 run analysis</a>. Run and benchmark artifacts were only read; no models, graders or containers were launched.</p>
<p class="caption">Reproduce with Python 3.11+ and matplotlib / numpy: <code>python base_forum/scripts/analyze_task_difficulty.py --out base_forum/analysis/swebenchpro-task-difficulty-20261028</code>. Public numeric snapshots are stored under sources/. The local benchmark files must match the pinned GitHub blob hashes. Raw prompts, tool arguments and credentials are not exported.</p></section>
</main></body></html>"""
    (out/'report.html').write_text(content)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out',type=Path,required=True)
    args=p.parse_args();out=args.out;src=out/'sources'
    refs=read(src/'published-reference.json');tree=read(src/'public-task-tree.json')
    root=Path('base_forum/.swebench-pro');hard=set((src/'hard51_ids.txt').read_text().splitlines())
    manifest={}
    def used(path):manifest[str(path.resolve())]=hashlib.sha256(path.read_bytes()).hexdigest()
    for path in src.iterdir():used(path)
    task_list=Path('base_forum/tasks/swebenchpro-10.tsv');used(task_list)
    ts=list(csv.DictReader([l for l in task_list.read_text().splitlines() if not l.startswith('#')],delimiter='\t'))
    v1={k:read(src/f) for k,f in [('kimi_k2_v1_2025','kimi-k2-v1-results.json'),('sonnet45_v1_2025','sonnet45-v1-results.json'),('gpt5_v1_2025','gpt5-v1-results.json')]}
    analysis_root=Path('base_forum/analysis')
    oldp=analysis_root/'swebenchpro-10-20261028/analysis.json'
    newp=analysis_root/'swebenchpro-k27-both-20261028/analysis.json'
    old,new=read(oldp),read(newp);used(oldp);used(newp)
    # Confirm underlying local run inputs still match the reconciled analysis reports.
    for dirname in ['swebenchpro-10-20261028','swebenchpro-k27-both-20261028']:
        pr=analysis_root/dirname/'provenance.json';used(pr)
        for path,digest in read(pr)['source_sha256'].items():
            assert hashlib.sha256(Path(path).read_bytes()).hexdigest()==digest,path
            manifest[path]=digest
    all_metrics=[];metadata={}
    for path in sorted((root/'v2/tasks').glob('*/solution/gold_patch.diff')):
        tid=path.parent.parent.name;config=path.parent.parent/'task.toml'
        for q in [path,config]:
            data=q.read_bytes();blob=hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
            assert blob==tree['files'][str(q.relative_to(root))],q
            used(q)
        metadata[tid]=tomllib.loads(config.read_text())['metadata']['difficulty']
        repo=tid.removeprefix('instance_').split('-',1)[0].replace('__','/')
        all_metrics.append(dict(task_id=tid,repo=repo,language='python' if repo in ['ansible/ansible','internetarchive/openlibrary','qutebrowser/qutebrowser'] else 'other',hard51=tid in hard,metadata_difficulty=metadata[tid],**patch_size(path)))
    assert len(all_metrics)==642 and len(hard)==51
    am={r['task_id']:r for r in all_metrics};a={r['task_id']:r for r in old['tasks']};b={r['task_id']:r for r in new['tasks']}
    assert set(a)==set(b)=={r['task'] for r in ts}
    rows=[]
    for i,t in enumerate(ts,1):
        tid=t['task'];x,y=a[tid],b[tid];m=am[tid]
        r=dict(label=f'T{i:02d}',task_id=tid,repo=x['repo'],short_title=x['short_title'],metadata_difficulty=metadata[tid],hard51=tid in hard,
               gold_additions=m['additions'],gold_deletions=m['deletions'],gold_changed_lines=m['changed_lines'],gold_files=m['files'],
               published_k27_v2_grade=None,published_k3_v2_grade=None,modern_public_grade_status='not located',
               our_k3_reward=x['reward'],our_k27_reward=y['reward'],our_k3_runtime_min=x['runtime_min'],our_k27_runtime_min=y['runtime_min'],
               our_k3_cost_usd=x['cost_usd'],our_k27_cost_usd=y['cost_usd'],scope_assessment=TASK_NOTES[x['prefix']])
        for k,data in v1.items():
            assert int(t[k])==int(data[tid]),(tid,k)
            r[k]=int(data[tid])
        r['historical_passes']=sum(r[k] for k in v1)
        rows.append(r)
    assert all(r['our_k3_reward']==r['our_k27_reward']==1 for r in rows)
    assert not any(r['hard51'] for r in rows)
    assert collections.Counter(metadata.values())=={'medium':642}
    stats={'public_commit':tree['commit'],'metadata_counts':dict(collections.Counter(metadata.values())),
           'hard51_overlap':sum(r['hard51'] for r in rows),'historical_selected_passes':{k:sum(r[k] for r in rows) for k in v1}}
    for name,items in [('selected',[am[r['task_id']] for r in rows]),('all_v2',all_metrics),('python_v2',[r for r in all_metrics if r['language']=='python'])]:
        stats[name]=dict(tasks=len(items),median_changed_lines=statistics.median(r['changed_lines'] for r in items),median_files=statistics.median(r['files'] for r in items),mean_changed_lines=statistics.mean(r['changed_lines'] for r in items))
    figures(rows,stats,out);build_report(rows,stats,refs,old,new,out)
    write_csv(out/'task-difficulty.csv',rows);write_csv(out/'benchmark-patch-scope.csv',all_metrics)
    (out/'analysis.json').write_text(json.dumps(dict(reviewed_at=refs['reviewed_at'],overview=stats,tasks=rows,published_references=refs),indent=2)+'\n')
    (out/'provenance.json').write_text(json.dumps(dict(source_sha256=manifest,public_commit=tree['commit'],verified_public_files=1284,generator_sha256={str(Path(__file__)):hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), 'base_forum/scripts/analyze_job.py':hashlib.sha256(Path('base_forum/scripts/analyze_job.py').read_bytes()).hexdigest()}),indent=2)+'\n')
    with zipfile.ZipFile(out/'charts.zip','w',zipfile.ZIP_DEFLATED) as z:
        for path in sorted([*out.glob('*.png'),*out.glob('*.svg')]):z.write(path,path.name)
    assert all(hashlib.sha256(Path(path).read_bytes()).hexdigest()==digest for path,digest in manifest.items())
    print(json.dumps(dict(report=str(out/'report.html'),overview=stats),indent=2))


if __name__=='__main__':main()

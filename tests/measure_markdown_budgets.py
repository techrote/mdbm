"""Measure parser expansion bounds in fresh subprocesses, without terminal timing.

Use --module with an extracted older mdbm.py for a same-input comparison. RSS
includes the interpreter/dependencies and source; it is not a token-size estimate.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import platform
import statistics
import subprocess
import sys
import time
from pathlib import Path


CASES={
    'inline-emphasis':lambda:'*x* '*150_000,
    'delimiter-run':lambda:'word '+'*'*700_000,
    'blank-lines':lambda:'\n'*1_000_000,
    'ordinary-checklist':lambda:'- [ ] task\n'*10_000,
}


def measure(module:Path,case:str):
    spec=importlib.util.spec_from_file_location('mdbm_budget_probe',module)
    if spec is None or spec.loader is None:raise RuntimeError('Cannot load runtime source')
    m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
    source=CASES[case]()
    started=time.perf_counter();parsed=m.MarkdownEngine().parse(source)
    elapsed=(time.perf_counter()-started)*1000
    if case=='ordinary-checklist':
        assert not parsed.diagnostics and len(parsed.blocks)==10_000
    peak=None
    try:
        import resource
        peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform!='darwin':peak*=1024
    except ImportError:pass
    return {'case':case,'source_characters':len(source),'source_lines':source.count('\n')+1,
            'parse_ms':round(elapsed,3),'process_peak_rss_bytes':peak,
            'preview_blocks':len(parsed.blocks),'diagnostics':list(parsed.diagnostics),
            'token_limit':m.MAX_PARSE_TOKENS,'source_line_limit':getattr(m,'MAX_PARSE_LINES',None)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--module',type=Path,default=Path(__file__).resolve().parents[1]/'mdbm.py')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--samples',type=int,default=3)
    parser.add_argument('--case',choices=CASES,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if not 1<=args.samples<=5:parser.error('--samples must be between 1 and 5')
    module=args.module.resolve()
    if args.case:
        print(json.dumps(measure(module,args.case)));return
    if args.output is None:parser.error('--output is required')
    results=[]
    for name in CASES:
        observations=[]
        for _ in range(args.samples):
            completed=subprocess.run([sys.executable,str(Path(__file__).resolve()),
                '--module',str(module),'--case',name],capture_output=True,text=True,
                encoding='utf-8',timeout=180,check=True)
            observations.append(json.loads(completed.stdout))
        record={'case':name,'observations':observations,
                'median_parse_ms':statistics.median(x['parse_ms'] for x in observations),
                'peak_rss_bytes':max((x['process_peak_rss_bytes'] or 0 for x in observations),default=0)}
        results.append(record)
        print(json.dumps({'case':name,'median_parse_ms':record['median_parse_ms'],
                          'peak_rss_bytes':record['peak_rss_bytes'],
                          'diagnostics':observations[-1]['diagnostics']}),flush=True)
    result={'schema':'mdbm-markdown-expansion-budget/1.0',
            'source_sha256':hashlib.sha256(module.read_bytes()).hexdigest(),
            'python':platform.python_version(),'platform':platform.platform(),
            'dependencies':{name:importlib.metadata.version(name) for name in
                ('markdown-it-py','mdit-py-plugins','regex','Pygments')},
            'scope':'Fresh process per sample. Headless parse only; RSS includes interpreter, '
                    'dependencies and source. No physical terminal or hard heap quota claim.',
            'cases':results}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')


if __name__=='__main__':main()

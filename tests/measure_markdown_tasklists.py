"""Measure checklist parsing and cancellation inside task postprocessing.

--module may point to an earlier git source. These are headless parser timings;
native input/presentation and machine-independent latency are not measured.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
import platform
import statistics
import sys
import time
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--module',type=Path,default=Path(__file__).resolve().parents[1]/'mdbm.py')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--samples',type=int,default=3)
    args=parser.parse_args()
    if not 1<=args.samples<=10: parser.error('--samples must be between 1 and 10')
    spec=importlib.util.spec_from_file_location('mdbm_tasklist_probe',args.module)
    if spec is None or spec.loader is None: parser.error('Cannot load --module')
    m=importlib.util.module_from_spec(spec); sys.modules[spec.name]=m; spec.loader.exec_module(m)
    result={'schema':'mdbm-tasklist-responsiveness/1.0',
        'source_sha256':hashlib.sha256(args.module.read_bytes()).hexdigest(),
        'python':platform.python_version(),'platform':platform.platform(),
        'scope':'Headless Markdown parsing; cancellation armed immediately before task-list postprocessing.',
        'cases':[]}
    factory=m.MarkdownEngine.parser
    for count in (500,1000,2000,5000,10000):
        source='- [ ] task\n'*count; times=[]; cancellation=[]
        for _ in range(args.samples):
            started=time.perf_counter(); parsed=m.MarkdownEngine().parse(source)
            times.append(round((time.perf_counter()-started)*1000,3))
            assert len(parsed.blocks)==count and not parsed.diagnostics
            clock={}
            def arm(state): clock['start']=time.perf_counter()
            def configured():
                md=factory(); md.core.ruler.before('github-tasklists','probe-arm-cancel',arm)
                return md
            m.MarkdownEngine.parser=staticmethod(configured)
            try:
                try: m.MarkdownEngine().parse(source,cancelled=lambda:'start' in clock)
                except m.CancelledWork:
                    cancellation.append(round((time.perf_counter()-clock['start'])*1000,3))
                else: raise AssertionError('Armed parse was not cancelled')
            finally: m.MarkdownEngine.parser=staticmethod(factory)
        result['cases'].append({'items':count,'parse_ms':times,'median_parse_ms':statistics.median(times),
                                'cancellation_ms':cancellation,'median_cancellation_ms':statistics.median(cancellation)})
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2))


if __name__=='__main__': main()

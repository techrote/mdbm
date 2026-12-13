"""Measure delivery of a fresh preview after replacing an in-progress parse.

The replacement is submitted once the obsolete parser reaches its first block.
No sleeps create workload: an event barrier makes that interleaving repeatable.
Use --module with an extracted earlier mdbm.py for a same-workload comparison.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import platform
import statistics
import sys
import threading
import time


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--module',type=Path,default=Path(__file__).resolve().parents[1]/'mdbm.py')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    spec=importlib.util.spec_from_file_location('mdbm_cancel_probe',args.module)
    m=importlib.util.module_from_spec(spec); sys.modules[spec.name]=m; spec.loader.exec_module(m)
    text=''.join(f'# Old {index}\n\nParagraph with **bold** and [link](#old-0).\n\n'
                 for index in range(10_000))
    factory=m.MarkdownEngine.parser
    timings=[]; old_completed=[]
    for _ in range(3):
        entered=threading.Event(); release=threading.Event(); finished=[]

        def instrumented():
            md=factory(); first=True

            def hold(state,*unused):
                nonlocal first
                if first and state.src.startswith('# Old'):
                    first=False; entered.set()
                    if not release.wait(30): raise RuntimeError('Replacement barrier timed out')
                return False

            md.block.ruler.before('table','probe-hold',hold)
            md.core.ruler.after('block','probe-complete',lambda state:finished.append(state.src.startswith('# Old')))
            return md

        m.MarkdownEngine.parser=staticmethod(instrumented)
        worker=m.PreviewWorker()
        try:
            worker.request('doc',text,1,80,False)
            if not entered.wait(30): raise RuntimeError('Parser entry timed out')
            started=time.perf_counter()
            worker.request('doc','# Current',2,80,False); release.set()
            with worker.condition:
                if not worker.condition.wait_for(lambda:worker.result is not None,timeout=60):
                    raise RuntimeError('Replacement preview timed out')
            result=worker.poll()
            assert result[1]==2 and result[3][0].headings[0].title=='Current'
            timings.append((time.perf_counter()-started)*1000)
            old_completed.append(any(finished))
        finally:
            release.set(); worker.close()
    result={'schema':'mdbm-parse-cancellation/1.0',
        'source_sha256':hashlib.sha256(args.module.read_bytes()).hexdigest(),
        'python':platform.python_version(),'platform':platform.platform(),
        'measurement':'Supersede at first block-rule entry; time through current preview delivery. '
                      'Old parser indexing and native terminal presentation are excluded.',
        'obsolete_source_characters':len(text),'obsolete_source_lines':text.count('\n')+1,
        'replacement_ms':[round(value,3) for value in timings],
        'median_ms':round(statistics.median(timings),3),
        'obsolete_block_phase_completed':old_completed}
    rendered=json.dumps(result,indent=2)+'\n'
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(rendered,encoding='utf-8')
    print(rendered)


if __name__=='__main__':main()

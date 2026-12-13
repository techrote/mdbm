"""Measure long-line input and visible-cell composition without a timing gate.

Run with the project's Python environment. --module can point to an earlier
mdbm.py extracted with git show for an otherwise identical before/after run.
These measurements exclude native terminal input and presentation latency.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path


def measured(action, samples):
    values=[]
    for _ in range(samples):
        started=time.perf_counter()
        action()
        values.append((time.perf_counter()-started)*1000)
    return {'samples':samples,'median_ms':round(statistics.median(values),3),
            'max_ms':round(max(values),3)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--module',type=Path,default=Path(__file__).resolve().parents[1]/'mdbm.py')
    parser.add_argument('--samples',type=int,default=5)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if not 1<=args.samples<=100: parser.error('--samples must be between 1 and 100')
    spec=importlib.util.spec_from_file_location('mdbm_long_line_probe',args.module)
    if spec is None or spec.loader is None: parser.error('Cannot load --module')
    m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m)
    result={'schema':'mdbm-long-line-responsiveness/1.0',
        'source_sha256':hashlib.sha256(args.module.read_bytes()).hexdigest(),
        'python':platform.python_version(),'platform':platform.platform(),
        'measurement':'Single printable ASCII source line; caret/viewport near its end; '
                      'headless 80x24 composed cells, no physical terminal timing.',
        'sizes':{}}
    with tempfile.TemporaryDirectory(prefix='mdbm-long-line-') as directory:
        for size in (10_000,100_000,500_000):
            text='a'*size
            config=m.load_config(Path(directory)/'mdbm.conf',raw={
                'schema':'mdbm-config/1.0','application':{'root':directory},
                'appearance':{'theme':'minimal','motion':'off'}})
            workspace=m.Workspace(config,restore=False,persist=False)
            doc=m.DocumentModel(text);workspace.set_document(doc)
            doc.move_to(size-5)
            workspace.memories[m.Tile.EDIT].scroll_x=size-45
            workspace.frame(80,24)
            timings={}
            timings['move_to']=measured(lambda:doc.move_to(size-5),args.samples)
            timings['left_arrow']=measured(lambda:doc.move('left'),args.samples)
            timings['hit_test']=measured(lambda:m.cell_to_offset(text,size-5),args.samples)
            timings['composed_frame']=measured(lambda:workspace.frame(80,24),args.samples)
            words=m.DocumentModel('word '*(size//5)+'last')
            words.move_to(len(words.text))
            timings['previous_word']=measured(lambda:words.move('word-left'),args.samples)
            timings['select_word']=measured(lambda:words.select_word(size-2),args.samples)
            result['sizes'][str(size)]=timings
    rendered=json.dumps(result,indent=2)+'\n'
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(rendered,encoding='utf-8')
    print(rendered)


if __name__=='__main__':main()

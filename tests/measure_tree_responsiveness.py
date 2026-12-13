"""Compare synchronous tree discovery with the interactive background lane.

Creates temporary empty Markdown files. File creation is excluded from timing.
No native terminal or network filesystem claim follows from this local probe.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import platform
import statistics
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import mdbm as m


def stats(values):
    if not values:return {'samples':0}
    ordered=sorted(values)
    return {'samples':len(values),'p50_ms':round(statistics.median(values),3),
            'p95_ms':round(ordered[min(len(ordered)-1,int(len(ordered)*.95))],3),
            'max_ms':round(max(values),3)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--files',type=int,default=20000)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if not 1<=args.files<=50000:parser.error('--files must be in 1..50000')
    synchronous=[];enqueued=[];input_frames=[];discovery=[]
    with tempfile.TemporaryDirectory(prefix='mdbm-tree-probe-') as temporary:
        root=Path(temporary)
        for index in range(args.files):(root/f'note-{index:05d}.md').touch()
        config=m.load_config(root/'missing.conf',raw={'schema':'mdbm-config/1.0',
            'application':{'root':str(root)},'appearance':{'theme':'minimal','motion':'off'}})
        workspace=m.Workspace(config,restore=False,persist=False)
        for _ in range(5):
            workspace._invalidate_tree()
            started=time.perf_counter();workspace.frame(80,24)
            synchronous.append((time.perf_counter()-started)*1000)
            workspace.tree_worker=m.FilesystemTreeWorker();workspace._invalidate_tree()
            try:
                started=time.perf_counter();workspace.frame(80,24)
                enqueued.append((time.perf_counter()-started)*1000)
                while workspace._tree_request is not None:
                    sample=time.perf_counter()
                    workspace.handle_key('right','input.right')
                    workspace._poll_tree();workspace.frame(80,24)
                    input_frames.append((time.perf_counter()-sample)*1000)
                    if time.perf_counter()-started>60:raise RuntimeError('Tree read timed out')
                    time.sleep(.01)
                discovery.append((time.perf_counter()-started)*1000)
                assert len(workspace.tree_cache)==min(args.files,20000)
            finally:
                workspace.tree_worker.close();workspace.tree_worker=None
    result={'schema':'mdbm-tree-responsiveness/1.0',
        'source_sha256':hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest(),
        'python':platform.python_version(),'platform':platform.platform(),
        'files':args.files,'measurement':'80x24 headless composition; five alternating synchronous/background reads of the same local directory; file creation and native terminal transport excluded.',
        'synchronous_scan_frame':stats(synchronous),
        'background_enqueue_frame':stats(enqueued),
        'input_to_frame_during_discovery':stats(input_frames),
        'background_discovery_total':stats(discovery)}
    rendered=json.dumps(result,indent=2)+'\n'
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(rendered,encoding='utf-8')
    print(rendered)


if __name__=='__main__':main()

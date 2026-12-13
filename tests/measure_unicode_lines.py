"""Measure cold/warm Unicode line interaction, without a timing gate.

--compare accepts an earlier mdbm.py extracted with git show. Both runtimes
run in one process; case order alternates, and no parse worker is started.
The composed frames do not measure a physical terminal or its font widths.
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


def load_runtime(path, label):
    spec=importlib.util.spec_from_file_location('mdbm_unicode_probe_'+label,path)
    if spec is None or spec.loader is None: raise RuntimeError('Cannot load '+str(path))
    module=importlib.util.module_from_spec(spec); sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    return module


def elapsed(action):
    started=time.perf_counter(); action()
    return round((time.perf_counter()-started)*1000,6)


def measure(module, directory, pattern, columns, cells, samples):
    config=module.load_config(directory/'mdbm.conf',raw={
        'schema':'mdbm-config/1.0','application':{'root':str(directory)},
        'appearance':{'theme':'minimal','motion':'off'}})
    workspace=module.Workspace(config,restore=False,persist=False)
    text=pattern*(columns//cells); doc=module.DocumentModel(text)
    workspace.set_document(doc)
    result={'source_characters':len(text),'display_columns':columns,
            'move_to_end_ms':elapsed(lambda:doc.move_to(len(text)))}
    workspace.memories[module.Tile.EDIT].scroll_x=columns-40
    result['first_frame_ms']=elapsed(lambda:workspace.frame(80,24))

    def input_frame():
        doc.move('left'); workspace.ensure_caret_visible(); workspace.frame(80,24)

    result['left_input_frame_ms']=[elapsed(input_frame) for _ in range(samples)]
    result['left_input_frame_median_ms']=round(statistics.median(result['left_input_frame_ms']),6)
    rect=workspace.geometry.contents[module.Tile.EDIT]
    result['pointer_ms']=[elapsed(lambda:workspace.editor_position(rect.right-3,rect.y))
                          for _ in range(samples)]

    def end_edit_frame():
        doc.insert('\u0301',sanitize=False)
        workspace.ensure_caret_visible(); workspace.frame(80,24)

    result['combining_insert_frame_ms']=elapsed(end_edit_frame)
    maps=getattr(doc,'_line_geometries',{})
    result['retained_checkpoint_points']=sum(len(item.offsets) for item in maps.values())
    result['retained_checkpoint_array_bytes']=sum(
        item.offsets.itemsize*len(item.offsets)+item.columns.itemsize*len(item.columns)
        for item in maps.values())
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--module',type=Path,default=Path(__file__).resolve().parents[1]/'mdbm.py')
    parser.add_argument('--compare',type=Path)
    parser.add_argument('--samples',type=int,default=3)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if not 1<=args.samples<=100: parser.error('--samples must be between 1 and 100')
    paths={'candidate':args.module}
    if args.compare: paths={'baseline':args.compare,**paths}
    modules={label:load_runtime(path,label) for label,path in paths.items()}
    result={'schema':'mdbm-unicode-line-responsiveness/1.0',
            'python':platform.python_version(),'platform':platform.platform(),
            'measurement':'One source line; caret and viewport at its end; cold composed 80x24 frame, '
                          'warm left-arrow+ensure-visible+frame, pointer hits, and one combining insertion+frame. '
                          'Case order alternates between runtimes; shared-host timings, no native terminal. '
                          'Checkpoint array bytes exclude Python metadata and allocator overhead.',
            'samples_per_warm_case':args.samples,
            'runtimes':{label:{'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'cases':{}}
                        for label,path in paths.items()}}
    patterns=[('CJK','界',2),('combining','e\u0301',1),('ZWJ','👩\u200d💻',1),('tabs','a\t',4)]
    with tempfile.TemporaryDirectory(prefix='mdbm-unicode-lines-') as directory:
        for index,(columns,label,pattern,cells) in enumerate(
                (columns,*pattern) for columns in (100_000,500_000) for pattern in patterns):
            labels=list(modules)
            if index%2: labels.reverse()
            for runtime in labels:
                case=label+'-'+str(columns)
                result['runtimes'][runtime]['cases'][case]=measure(
                    modules[runtime],Path(directory),pattern,columns,cells,args.samples)
                print(runtime+' '+case+' complete',file=sys.stderr,flush=True)
    rendered=json.dumps(result,indent=2)+'\n'
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(rendered,encoding='utf-8')
    print(rendered)


if __name__=='__main__': main()

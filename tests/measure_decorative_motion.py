"""Record final visible decorative changes without exporting animated images.

Pass --module an older mdbm.py extracted with git show for a source-bound
comparison. Frame clocks are simulated; timings measure cell composition only.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    root=Path(__file__).resolve().parents[1]
    parser.add_argument('--module',type=Path,default=root/'mdbm.py')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    spec=importlib.util.spec_from_file_location('mdbm_motion_probe',args.module)
    if spec is None or spec.loader is None: parser.error('Cannot load --module')
    m=importlib.util.module_from_spec(spec); sys.modules[spec.name]=m; spec.loader.exec_module(m)
    raw=copy.deepcopy(m.MINIMAL_THEME)
    raw['id']='density-probe'; raw['fps']=30
    raw['palette']['paper']='#000000'
    raw['styles']['probe']={'fg':'#ffffff','bg':'#000000'}
    raw['patterns']={'full':{'kind':'noise','glyphs':['█'],'density':0.0}}
    raw['layers']=[{'id':'full','slot':'outer','pattern':'full','style':'probe'}]
    raw['animations']=[{'id':'density','target':'layer.full','property':'density',
                        'values':[0.0,1.0]*15,'duration':1.0,'loop':True}]
    themes=[m.ThemeCompiler().compile(raw)]
    themes.extend(m.ThemeCompiler().compile(m.ThemeCompiler.read(path))
                  for path in sorted((root/'themes').glob('*.theme')))
    result={'schema':'mdbm-decorative-cadence/1.0',
        'source_sha256':hashlib.sha256(args.module.read_bytes()).hexdigest(),
        'python':platform.python_version(),'platform':platform.platform(),
        'scope':'Two seconds at 30 simulated frames per second, seed17, normal motion. '
                'Only cells that remain on visible decorative plane0 are compared. '
                'This is a logical-cell cadence audit, not a physical flash-threshold certification.',
        'cases':[]}
    with tempfile.TemporaryDirectory(prefix='mdbm-motion-') as directory:
        for theme in themes:
            for width,height in ((80,24),(120,40)):
                config=m.load_config(Path(directory)/'mdbm.conf',raw={
                    'schema':'mdbm-config/1.0','application':{'root':directory},
                    'appearance':{'theme':'minimal','motion':'normal','seed':17},
                    'session':{'fps':30}})
                w=m.Workspace(config,restore=False,persist=False)
                w.theme=theme; w.painter=m.ThemePainter(theme); previous=None
                changes=[]; timings=[]
                for tick in range(61):
                    w.clock=(tick+.25)/30
                    w.cue='save-success' if tick>=30 else 'startup'; w.cue_time=1 if tick>=30 else 0
                    started=time.perf_counter(); canvas=w.frame(width,height)
                    timings.append(round((time.perf_counter()-started)*1000,3))
                    if previous is not None:
                        changes.append(sum(a!=b and a.plane==b.plane==0
                                           for a,b in zip(canvas.cells,previous.cells)))
                    previous=canvas
                result['cases'].append({'theme':theme.id,'width':width,'height':height,
                    'area_limit':width*height//8,'decorative_changed_cells':changes,
                    'large_changes':sum(n>width*height//8 for n in changes),
                    'frame_ms':timings,'median_frame_ms':round(statistics.median(timings),3)})
                if w.store: w.store.close()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'output':str(args.output),'source_sha256':result['source_sha256'],
        'cases':len(result['cases']),'maximum_large_changes':max(c['large_changes'] for c in result['cases']),
        'density_cases':[c for c in result['cases'] if c['theme']=='density-probe']},indent=2))


if __name__=='__main__': main()

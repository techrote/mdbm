"""Compare session metadata construction on two frozen MDBM runtimes.

Opt-in evidence generation, outside pytest. No private state is published and
no source documents or network resources are read. See PERSISTENCE_PROBE.md.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.metadata
import importlib.util
import inspect
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any


def source_from_git(repository: Path, revision: str) -> tuple[bytes,str]:
    resolved=subprocess.check_output(['git','-C',str(repository),'rev-parse','--verify',
                                      '--end-of-options',revision+'^{commit}'],timeout=10).decode().strip()
    source=subprocess.check_output(['git','-C',str(repository),'show',resolved+':mdbm.py'],timeout=10)
    if len(source)>8*1024*1024: raise ValueError('Runtime source exceeds the 8 MiB benchmark limit')
    return source,resolved


def load_runtime(name: str, source: bytes, directory: Path) -> Any:
    path=directory/(name+'.py'); path.write_bytes(source); path.chmod(0o444)
    spec=importlib.util.spec_from_file_location('_mdbm_navigation_'+name,path)
    if spec is None or spec.loader is None: raise RuntimeError('Cannot import frozen runtime')
    module=importlib.util.module_from_spec(spec); sys.modules[spec.name]=module
    spec.loader.exec_module(module)
    return module


def prepare(module: Any, root: Path, documents: int, keys: set[str]) -> Any:
    raw={'schema':'mdbm-config/1.0',
         'application':{'root':str(root),'state_directory':str(root/'.mdbm')},
         'appearance':{'theme':'minimal','motion':'off','theme_directories':[]}}
    config=module.load_config(root/'mdbm.conf',raw=raw)
    workspace=module.Workspace(config,restore=False,persist=False)
    workspace.documents=[]
    for index in range(documents):
        state=workspace._make_document_state(module.DocumentModel('draft '+str(index)),f'{index:032x}')
        state.contents_collapsed=set(keys)
        workspace.documents.append(state)
    workspace._bind_document_state(workspace.documents[0],emit=False)
    return workspace


def encoded(record: Any) -> bytes:
    return json.dumps(record,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode('utf-8')


def benchmark(args: argparse.Namespace) -> dict[str,Any]:
    sources={name:source_from_git(args.repository,getattr(args,name)) for name in ('baseline','candidate')}
    dependencies={}
    for package in ('prompt-toolkit','markdown-it-py','mdit-py-plugins','regex','wcwidth'):
        try: dependencies[package]=importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError: dependencies[package]=None
    report={'schema':'mdbm-navigation-persistence-benchmark/1.0',
            'started_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'python':sys.version,'platform':platform.platform(),
            'python_hash_seed':os.environ.get('PYTHONHASHSEED','random per process'),
            'helper_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'dependencies':dependencies,
            'settings':{'documents':args.documents,'keys_per_document':args.keys,
                        'unicode_characters_per_key':args.unicode_characters,'samples':args.samples,
                        'warmups_per_runtime':1,'key_template':'heading-{index:06d}-'+'猫'*args.unicode_characters},
            'scope':'Session metadata construction only; accumulated live navigation sets; '
                    'no disk persistence, terminal rendering, parsing or network. Runtime sources are frozen Git blobs; '
                    'timed order alternates between samples. Machine load and Python hash seed affect timings.',
            'runtimes':{}}
    keys={f'heading-{index:06d}-'+'猫'*args.unicode_characters for index in range(args.keys)}
    with tempfile.TemporaryDirectory(prefix='mdbm-navigation-benchmark-',dir=args.temp_dir) as temporary:
        directory=Path(temporary); root=directory/'workspace'; root.mkdir()
        modules={name:load_runtime(name,source[0],directory) for name,source in sources.items()}
        workspaces={name:prepare(module,root,args.documents,keys) for name,module in modules.items()}
        records={}; samples={name:[] for name in modules}
        try:
            for name,workspace in workspaces.items(): records[name]=workspace.session_data()
            if encoded(records['baseline'])!=encoded(records['candidate']):
                raise AssertionError('Warmup sessions differ between baseline and candidate')
            for index in range(args.samples):
                order=('baseline','candidate') if index%2==0 else ('candidate','baseline')
                for name in order:
                    started=time.perf_counter(); record=workspaces[name].session_data()
                    samples[name].append((time.perf_counter()-started)*1000)
                    if encoded(record)!=encoded(records[name]):
                        raise AssertionError(name+' metadata changed across repeated samples')
                    records[name]=record
            output=encoded(records['baseline'])
            if output!=encoded(records['candidate']):
                raise AssertionError('Measured sessions are not byte-equivalent')
            for name,workspace in workspaces.items():
                if any(state.contents_collapsed!=keys for state in workspace.documents):
                    raise AssertionError(name+' changed live navigation keys')
                if len(workspace.documents)!=args.documents or any(state.id!=f'{index:032x}' or
                        state.doc.text!='draft '+str(index) for index,state in enumerate(workspace.documents)):
                    raise AssertionError(name+' changed document identity or source')
                source,revision=sources[name]
                report['runtimes'][name]={
                    'git_revision':revision,'source_sha256':hashlib.sha256(source).hexdigest(),
                    'source_bytes':len(source),'samples_ms':[round(value,6) for value in samples[name]],
                    'median_ms':round(statistics.median(samples[name]),6),
                    'minimum_ms':round(min(samples[name]),6),'maximum_ms':round(max(samples[name]),6),
                    'persisted_keys_per_document':[len(item['contents_collapsed'])
                                                  for item in records[name]['documents']],
                    # Retain the exact algorithms even if the local comparison
                    # revisions are not ancestors of a later published tree.
                    'selection_function':inspect.getsource(modules[name].Workspace._persisted_strings)}
            report['checks']={'byte_equivalent_sessions':True,'session_bytes':len(output),
                              'unchanged_live_keys':True,'unchanged_document_identity_and_text':True,
                              'session_sha256':hashlib.sha256(output).hexdigest(),
                              'live_keys_per_document':args.keys,
                              'temporary_state_created':(root/'.mdbm').exists()}
            if report['checks']['temporary_state_created']:
                raise AssertionError('Metadata benchmark unexpectedly created private state')
            report['median_speedup']=round(statistics.median(samples['baseline'])/
                                           statistics.median(samples['candidate']),6)
            report['passed']=True
        finally:
            for workspace in workspaces.values(): workspace.github.close()
    return report


def main() -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--baseline',required=True,help='Git commit containing the earlier mdbm.py')
    parser.add_argument('--candidate',required=True,help='Git commit containing the new mdbm.py')
    parser.add_argument('--documents',type=int,default=32)
    parser.add_argument('--keys',type=int,default=20_000)
    parser.add_argument('--unicode-characters',type=int,default=100)
    parser.add_argument('--samples',type=int,default=5)
    parser.add_argument('--temp-dir',type=Path,default=Path('/tmp') if Path('/tmp').is_dir() else None)
    parser.add_argument('--output',type=Path,help='New JSON report file; stdout is always printed')
    args=parser.parse_args()
    if not 1<=args.documents<=32 or not 1<=args.keys<=100_000:
        parser.error('Use 1..32 documents and 1..100000 keys per document')
    if not 0<=args.unicode_characters<=200 or not 3<=args.samples<=25:
        parser.error('Use 0..200 Unicode characters per key and 3..25 samples')
    if args.documents*args.keys>3_200_000:
        parser.error('Total live key memberships exceed the bounded workload')
    if args.output is not None and args.output.exists(): parser.error('Output report already exists')
    report=benchmark(args); output=json.dumps(report,ensure_ascii=True,indent=2)+'\n'
    if args.output is not None:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        with args.output.open('x',encoding='utf-8') as stream: stream.write(output)
    print(output,end='')
    return 0


if __name__=='__main__':
    raise SystemExit(main())

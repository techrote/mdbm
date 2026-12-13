"""Validate source-distribution completeness and collect its own regression suite."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    args=parser.parse_args()
    archives=list(args.directory.resolve().glob('mdbm_workspace-*.tar.gz'))
    if len(archives)!=1: parser.error('Expected exactly one MDBM source archive')
    with tempfile.TemporaryDirectory(prefix='mdbm-sdist-') as temporary:
        temporary=Path(temporary)
        with tarfile.open(archives[0]) as source:
            source.extractall(temporary,filter='data')
        roots=[p for p in temporary.iterdir() if p.is_dir()]
        assert len(roots)==1
        root=roots[0]
        for name in ('0Start.cmd','1Setup.cmd','start.sh','mdbm.conf','mdbm-minimal.conf','mdbm-tight.conf','requirements.txt',
                     'tools/build_windows_portable.py','tests/conftest.py','tests/render_support.py',
                     'tests/golden/frames.json','tests/fixtures/legacy-safe.theme'):
            assert (root/name).is_file(), 'Source archive missing '+name
        environment=os.environ.copy();environment.pop('PYTHONPATH',None)
        subprocess.run([sys.executable,'-m','pytest','--collect-only','-q'],cwd=root,
                       env=environment,check=True,timeout=60,stdout=subprocess.DEVNULL)
        subprocess.run([sys.executable,'mdbm.py','--version'],cwd=root,env=environment,check=True,timeout=15)
        print('Extracted source archive has launchers, tools, fixtures and collectable tests.')


if __name__=='__main__': main()

"""Verify a portable ZIP, relocate it and execute its own isolated interpreter."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

VERIFY = r'''
import asyncio, importlib.metadata, json, pathlib, sys
import mdbm as m
app=pathlib.Path(sys.argv[1]).resolve()
assert pathlib.Path(m.__file__).resolve()==app/'mdbm.py'
assert pathlib.Path(sys.executable).resolve()==app/'.runtime'/'python.exe'
assert sys.flags.isolated and sys.flags.ignore_environment
assert m.DATA_DIR.resolve()==app
assert m.HAVE_MDIT_PLUGINS
expected=json.loads((app/'PORTABLE-MANIFEST.json').read_text(encoding='utf-8'))
for package in expected['dependencies']:
    assert importlib.metadata.version(package['name'])==package['version']
catalog=m.ThemeCatalog([app/'themes'])
assert not catalog.diagnostics and len(catalog.compiled)>=28
root=pathlib.Path.cwd()
config=m.load_config(root/'mdbm.conf',raw={'schema':'mdbm-config/1.0',
    'application':{'root':str(root),'state_directory':str(root/'.mdbm')},
    'appearance':{'theme':'minimal','motion':'off'}})
workspace=m.Workspace(config,restore=False,persist=False)
workspace.set_document(m.DocumentModel('# Portable\n\nEditable UTF-8: café 雪\n'))
workspace.doc.insert('new ')
workspace.perform_save(root/'saved.md',None)
assert (root/'saved.md').read_text(encoding='utf-8')==workspace.doc.text
workspace.frame(80,24); workspace.parse_sync(workspace.preview_width)
assert len(workspace.frame(80,24).plain().splitlines())==24
script=root/'owned.py'
script.write_text('import sys\nprint("portable-script-ok",sys.argv[1],flush=True)\n',encoding='utf-8')
runner=m.ScriptRunner()
asyncio.run(runner.run(script,['argument with spaces'],[script]))
assert runner.returncode==0,runner.output
assert 'portable-script-ok argument with spaces' in runner.output
assert not (root/'.mdbm').exists()
print('Portable runtime, package versions, themes, Unicode editing, save, render and Windows script job passed.')
'''


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    args=parser.parse_args()
    archives=list(args.directory.resolve().glob('MDBM-Windows-x64-*.zip'))
    if len(archives)!=1: parser.error('Expected exactly one portable ZIP')
    archive=archives[0]
    digest=hashlib.sha256(archive.read_bytes()).hexdigest()
    assert archive.with_suffix('.zip.sha256').read_text(encoding='ascii').split()[0]==digest
    with tempfile.TemporaryDirectory(prefix='mdbm relocated space-') as temporary:
        temporary=Path(temporary)
        with zipfile.ZipFile(archive) as bundle:
            manifest=json.loads(bundle.read('MDBM/PORTABLE-MANIFEST.json'))
            assert set(bundle.namelist())=={'MDBM/'+p for p in manifest['files']}|{'MDBM/PORTABLE-MANIFEST.json'}
            for relative,expected in manifest['files'].items():
                assert hashlib.sha256(bundle.read('MDBM/'+relative)).hexdigest()==expected,relative
            bundle.extractall(temporary)
        app=temporary/'MDBM'; work=temporary/'user workspace'; work.mkdir()
        environment=os.environ.copy()
        # The package must ignore external import injection and not need the
        # setup-python interpreter or venv via PATH/PYTHONPATH/PYTHONHOME.
        poison=temporary/'poison'; poison.mkdir()
        (poison/'mdbm.py').write_text('raise RuntimeError("External PYTHONPATH used")')
        environment['PYTHONPATH']=str(poison); environment['PYTHONHOME']=str(poison)
        environment['PATH']=str(Path(os.environ['SystemRoot'])/'System32')
        python=app/'.runtime'/'python.exe'
        subprocess.run([str(python),'-c',VERIFY,str(app)],cwd=work,env=environment,check=True,timeout=30)
        subprocess.run([str(python),str(app/'mdbm.py'),'--version'],cwd=work,env=environment,check=True,timeout=15)
        # Real cmd entry point, not a substitute Python invocation.
        command=['cmd.exe','/d','/c',str(app/'0Start.cmd'),'--version']
        launched=subprocess.run(command,cwd=work,env=environment,check=True,capture_output=True,text=True,timeout=15)
        assert 'MDBM ' in launched.stdout,launched
        print(launched.stdout.strip())
        print('Relocated 0Start.cmd passed with only System32 on PATH; SHA256 '+digest)


if __name__=='__main__': main()

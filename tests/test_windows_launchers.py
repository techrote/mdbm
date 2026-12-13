"""Real batch entry points plus an offline reproduction of misdirected pip installs."""
import base64
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest

from windows_batch import batch_command


ROOT=Path(__file__).resolve().parents[1]
WINDOWS=pytest.mark.skipif(os.name!='nt',reason='Native cmd launcher semantics')
RUNTIME_MODULES=('prompt_toolkit','markdown_it','mdit_py_plugins','pygments','wcwidth','send2trash','regex')


def wheel_fixture(directory, modules):
    wheel=directory/'mdbm_launcher_probe-1.0-py3-none-any.whl'
    metadata='mdbm_launcher_probe-1.0.dist-info/'
    files={name+'.py':b'PROBE = "installed"\n' for name in modules}
    files[metadata+'METADATA']=b'Metadata-Version: 2.1\nName: mdbm-launcher-probe\nVersion: 1.0\n'
    files[metadata+'WHEEL']=b'Wheel-Version: 1.0\nGenerator: mdbm-launcher-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n'
    records=io.StringIO(); writer=csv.writer(records,lineterminator='\n')
    for name,body in files.items():
        digest=base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b'=').decode()
        writer.writerow([name,'sha256='+digest,str(len(body))])
    writer.writerow([metadata+'RECORD','',''])
    files[metadata+'RECORD']=records.getvalue().encode()
    with zipfile.ZipFile(wheel,'w') as archive:
        for name,body in files.items(): archive.writestr(name,body)
    return wheel


def venv_python(directory):
    return directory/('Scripts/python.exe' if os.name=='nt' else 'bin/python')


def clean_pip_environment():
    environment=os.environ.copy()
    for name in ('PIP_TARGET','PIP_PREFIX','PIP_USER','PYTHONHOME','PYTHONPATH'):
        environment.pop(name,None)
    environment['PIP_CONFIG_FILE']=os.devnull
    environment['PIP_NO_INDEX']='1'
    environment['PIP_DISABLE_PIP_VERSION_CHECK']='1'
    return environment


def test_pip_target_can_report_success_outside_venv_and_clearing_it_repairs_install(tmp_path):
    environment=tmp_path/'venv'
    subprocess.run([sys.executable,'-I','-m','venv',str(environment)],check=True,
                   capture_output=True,timeout=60)
    python=venv_python(environment); wheel=wheel_fixture(tmp_path,('launcher_probe',))
    variables=clean_pip_environment(); wrong=tmp_path/'wrong target'
    variables['PIP_TARGET']=str(wrong)
    command=[str(python),'-I','-m','pip','--disable-pip-version-check','install','--no-deps',str(wheel)]
    result=subprocess.run(command,env=variables,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,(result.stdout,result.stderr)
    assert (wrong/'launcher_probe.py').is_file()
    failed=subprocess.run([str(python),'-I','-c','import launcher_probe'],env=variables,
                          capture_output=True,text=True,timeout=10)
    assert failed.returncode!=0 and 'launcher_probe' in failed.stderr
    for name in ('PIP_TARGET','PIP_PREFIX','PIP_USER'): variables.pop(name,None)
    result=subprocess.run(command,env=variables,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,(result.stdout,result.stderr)
    verified=subprocess.run([str(python),'-I','-c','import launcher_probe; print(launcher_probe.__file__)'],
                            env=variables,capture_output=True,text=True,timeout=10)
    assert verified.returncode==0 and str(environment).casefold() in verified.stdout.casefold()


def launcher_app(tmp_path):
    app=tmp_path/'App space !literal! & (雪)'; app.mkdir()
    shutil.copyfile(ROOT/'0Start.cmd',app/'0Start.cmd')
    (app/'mdbm.py').write_text(
        'import json,os,pathlib,sys\n'
        'print("MDBM_LAUNCHER_PROBE "+json.dumps({"args":sys.argv[1:],"cwd":str(pathlib.Path.cwd()),'
        '"isolated":sys.flags.isolated,"ignore_environment":sys.flags.ignore_environment}),flush=True)\n'
        'raise SystemExit(int(os.environ.get("MDBM_PROBE_EXIT","0")))\n',encoding='utf-8')
    subprocess.run([sys.executable,'-I','-m','venv','--without-pip',str(app/'.venv')],
                   check=True,capture_output=True,timeout=30)
    return app


@WINDOWS
@pytest.mark.parametrize('returncode',[0,37])
def test_source_launcher_keeps_relative_args_cwd_isolation_and_exit_status(tmp_path,returncode):
    app=launcher_app(tmp_path); caller=tmp_path/'caller workspace'; caller.mkdir()
    poison=tmp_path/'poison'; poison.mkdir()
    (poison/'json.py').write_text('raise RuntimeError("PYTHONPATH injection")\n')
    environment=os.environ.copy()
    environment.update(PYTHONHOME=str(poison),PYTHONPATH=str(poison),MDBM_PROBE_EXIT=str(returncode))
    arguments=('note ! & (雪)100%.md','--snapshot','80x24','literal & argument')
    result=subprocess.run(batch_command(app/'0Start.cmd',*arguments),cwd=caller,env=environment,
                          input='\n',capture_output=True,text=True,timeout=20)
    assert result.returncode==returncode,(result.stdout,result.stderr)
    line=next(line for line in result.stdout.splitlines() if line.startswith('MDBM_LAUNCHER_PROBE '))
    observed=json.loads(line.removeprefix('MDBM_LAUNCHER_PROBE '))
    assert observed=={'args':list(arguments),'cwd':str(caller),'isolated':1,'ignore_environment':1}
    assert not result.stderr


@WINDOWS
def test_source_launcher_disables_inherited_delayed_expansion_for_its_directory(tmp_path):
    app=launcher_app(tmp_path)
    # A relative entry point survives cmd's own initial parsing while %~dp0
    # inside the batch file contains the literal exclamation marks.
    result=subprocess.run(batch_command('0Start.cmd','--version',delayed=True),cwd=app,
                          input='\n',capture_output=True,text=True,timeout=20)
    assert result.returncode==0,(result.stdout,result.stderr)
    assert not result.stderr and 'MDBM_LAUNCHER_PROBE' in result.stdout


@WINDOWS
@pytest.mark.parametrize('missing_import',[False,True])
def test_setup_keeps_install_in_venv_and_reports_missing_imports(tmp_path,missing_import):
    app=tmp_path/'Setup space !literal! & (雪)'; app.mkdir()
    shutil.copyfile(ROOT/'1Setup.cmd',app/'1Setup.cmd')
    modules=tuple(name for name in RUNTIME_MODULES if not missing_import or name!='regex')
    wheel=wheel_fixture(app,modules)
    (app/'requirements.txt').write_text(wheel.as_uri()+'\n',encoding='utf-8')
    environment=clean_pip_environment()
    poison=tmp_path/'wrong destination'
    environment.update(PYTHONHOME=str(poison),PYTHONPATH=str(poison),PIP_TARGET=str(poison),
                       PIP_PREFIX=str(poison),PIP_USER='1')
    # Force the real "python" fallback without relying on a machine's py
    # launcher configuration; setup installs the local fixture wheel offline.
    environment['PATH']=str(Path(sys.executable).parent)+os.pathsep+str(Path(os.environ['SystemRoot'])/'System32')
    caller=tmp_path/'caller'; caller.mkdir()
    observed_cwd=caller/'cwd.json'; wrapper=caller/'invoke.cmd'
    environment.update(MDBM_TEST_LAUNCHER=str(app/'1Setup.cmd'),MDBM_TEST_PYTHON=sys.executable,
                       MDBM_TEST_CWD_OUTPUT=str(observed_cwd))
    wrapper.write_bytes(('@echo off\r\nsetlocal DisableDelayedExpansion\r\n'
        'call "%MDBM_TEST_LAUNCHER%"\r\nset "rc=%errorlevel%"\r\n'
        '"%MDBM_TEST_PYTHON%" -I -c "import json,os; '
        'open(os.environ[\'MDBM_TEST_CWD_OUTPUT\'],\'w\',encoding=\'utf-8\').write(json.dumps(os.getcwd()))"\r\n'
        'exit /b %rc%\r\n').encode('ascii'))
    result=subprocess.run(batch_command(wrapper),cwd=caller,env=environment,
                          input='\n',capture_output=True,text=True,timeout=60)
    assert (app/'.venv'/'pyvenv.cfg').is_file(),(result.stdout,result.stderr)
    assert json.loads(observed_cwd.read_text(encoding='utf-8'))==str(caller)
    assert not poison.exists()
    if missing_import:
        assert result.returncode==1 and 'Setup failed.' in result.stdout
        assert 'Setup complete.' not in result.stdout
    else:
        assert result.returncode==0 and 'Setup complete.' in result.stdout,(result.stdout,result.stderr)
        check=subprocess.run([str(venv_python(app/'.venv')),'-I','-c',
            'import json,prompt_toolkit; print(json.dumps(prompt_toolkit.__file__))'],
            capture_output=True,text=True,timeout=10)
        assert check.returncode==0 and Path(json.loads(check.stdout)).is_relative_to(app/'.venv')

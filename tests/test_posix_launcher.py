"""Exercise the shipped POSIX shell launcher from a different workspace."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


pytestmark = pytest.mark.skipif(os.name == 'nt', reason='POSIX shell launcher')
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('poisoned,returncode', [(False, 0), (True, 0), (True, 37)])
def test_start_keeps_caller_paths_and_isolates_python_environment(tmp_path, poisoned, returncode):
    app = tmp_path/'app space ! & (雪) $literal'; app.mkdir()
    shutil.copyfile(ROOT/'start.sh', app/'start.sh')
    (app/'mdbm.py').write_text(
        'import json,os,sys\n'
        'print(json.dumps({"argv":sys.argv[1:], "cwd":os.getcwd(),'
        '"isolated":sys.flags.isolated, "ignore_environment":sys.flags.ignore_environment}))\n'
        'raise SystemExit(int(os.environ["MDBM_PROBE_EXIT"]))\n', encoding='utf-8')
    subprocess.run([sys.executable, '-I', '-m', 'venv', '--without-pip', str(app/'.venv')],
                   check=True, capture_output=True, timeout=30)
    caller = tmp_path/'user workspace'; caller.mkdir()
    environment = os.environ.copy()
    environment['MDBM_PROBE_EXIT'] = str(returncode)
    environment['CDPATH'] = str(tmp_path/'unrelated CDPATH')
    for name in ('PYTHONHOME', 'PYTHONPATH'):
        environment.pop(name, None)
    if poisoned:
        poison = tmp_path/'poison'; poison.mkdir()
        (poison/'json.py').write_text('raise RuntimeError("External import")\n')
        environment.update(PYTHONHOME=str(poison), PYTHONPATH=str(poison))
    arguments = ['note ! & (雪)100%.md', '--config', 'local config.toml',
                 'literal $HOME $(exit 9) ; `exit 8` *.md', '']
    result = subprocess.run(['sh', str(app/'start.sh'), *arguments], cwd=caller,
                            env=environment, capture_output=True, text=True, timeout=15)
    assert result.returncode == returncode, (result.stdout, result.stderr)
    assert not result.stderr
    assert json.loads(result.stdout) == {'argv': arguments, 'cwd': str(caller),
                                       'isolated': 1, 'ignore_environment': 1}

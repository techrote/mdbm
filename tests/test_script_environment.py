"""Approved scripts keep the launcher's interpreter despite inherited Python settings."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import mdbm as m


@pytest.mark.parametrize('poison_home', [False, True])
def test_isolated_parent_runs_sibling_script_with_poisoned_python_environment(tmp_path, poison_home):
    directory = tmp_path/'approved siblings 雪'; directory.mkdir()
    (directory/'sibling.py').write_text('VALUE="sibling-ok"\n', encoding='utf-8')
    script = directory/'allowed.py'
    script.write_text(
        'import json, os, sibling, sys\n'
        'print(json.dumps({"args":sys.argv[1:],"sibling":sibling.VALUE,'
        '"setting":os.environ["MDBM_SCRIPT_USER_SETTING"],'
        '"ignore_environment":sys.flags.ignore_environment,"utf8":sys.flags.utf8_mode}))\n'
        'print("café 雪")\n', encoding='utf-8')
    poison = tmp_path/'external python'; poison.mkdir()
    marker = tmp_path/'pythonpath-executed'
    (poison/'sitecustomize.py').write_text(
        'import os\nfrom pathlib import Path\n'
        'Path(os.environ["MDBM_SCRIPT_POISON_MARKER"]).touch()\n', encoding='utf-8')
    (poison/'json.py').write_text('raise RuntimeError("External PYTHONPATH import")\n', encoding='utf-8')
    environment = os.environ.copy()
    environment.pop('PYTHONHOME', None)
    environment.update(PYTHONPATH=str(poison), PYTHONIOENCODING='ascii',
                       MDBM_SCRIPT_POISON_MARKER=str(marker), MDBM_SCRIPT_USER_SETTING='preserved')
    if poison_home: environment['PYTHONHOME'] = str(poison)
    arguments = ['space argument', '; no shell', '☃', '']
    parent = '''import asyncio, json, pathlib, sys
sys.path.insert(0, sys.argv[1])
import mdbm as m
path=pathlib.Path(sys.argv[2]); runner=m.ScriptRunner()
asyncio.run(runner.run(path,json.loads(sys.argv[3]),[path]))
print(json.dumps({'parent_isolated':sys.flags.isolated,'returncode':runner.returncode,'output':runner.output}))
'''
    result = subprocess.run([sys.executable, '-I', '-c', parent, str(m.APP_DIR), str(script), json.dumps(arguments)],
                            cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, (result.stdout, result.stderr)
    observed = json.loads(result.stdout)
    assert observed['parent_isolated'] == 1
    assert observed['returncode'] == 0, observed['output']
    lines = observed['output'].splitlines()
    assert json.loads(lines[0]) == {'args': arguments, 'sibling': 'sibling-ok', 'setting': 'preserved',
                                  'ignore_environment': 1, 'utf8': 1}
    assert lines[1] == 'café 雪'
    assert not marker.exists()

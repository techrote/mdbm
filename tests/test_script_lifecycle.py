"""Real process-tree and inherited-pipe regressions for trusted scripts."""
import asyncio
import contextlib
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import zipfile

import pytest
import mdbm as m


async def ready(runner, text='ready', seconds=5):
    deadline=time.monotonic()+seconds
    while text not in runner.output:
        if time.monotonic()>deadline:
            raise AssertionError('Script did not become ready: '+runner.output)
        await asyncio.sleep(.01)


def script(tmp_path, source, name='script.py'):
    path=tmp_path/name
    path.write_text(source,encoding='utf-8')
    return path


def test_script_stdin_does_not_capture_terminal(tmp_path):
    path=script(tmp_path,"import sys\nprint(repr(sys.stdin.read()), flush=True)\n")
    runner=m.ScriptRunner()
    asyncio.run(asyncio.wait_for(runner.run(path,[],[path]),5))
    assert runner.returncode==0 and runner.output.strip()=="''"


def test_script_preserves_arguments_and_sibling_imports(tmp_path):
    script(tmp_path,"VALUE='sibling-ok'\n",'sibling.py')
    path=script(tmp_path,"import json, sibling, sys\nprint(sibling.VALUE)\nprint(json.dumps(sys.argv[1:]))\n")
    runner=m.ScriptRunner()
    asyncio.run(runner.run(path,['space argument','; no shell','☃'],[path]))
    assert runner.returncode==0
    assert 'sibling-ok' in runner.output
    import json
    assert json.loads(runner.output.splitlines()[1])==['space argument','; no shell','☃']


@pytest.mark.parametrize('entry',['archive','empty'])
def test_windows_bootstrap_keeps_isolated_runtime_paths(tmp_path,entry):
    """An embedded interpreter starts with its stdlib ZIP, not a cwd slot."""
    archive=tmp_path/'runtime standard library.zip'
    with zipfile.ZipFile(archive,'w') as bundle:
        bundle.writestr('runtime_probe.py',"VALUE='runtime-archive-ok'\n")
    script(tmp_path,"VALUE='sibling-ok'\n",'sibling.py')
    path=script(tmp_path,"import json, pkgutil, runtime_probe, sibling, sys\n"
                "print(json.dumps([runtime_probe.VALUE,sibling.VALUE,sys.argv[1:],sys.path]))\n")
    prefix="import sys\nsys.path.insert(0,sys.argv.pop(1))\n"
    if entry=='empty': prefix+="sys.path.insert(0,'')\n"
    result=subprocess.run([sys.executable,'-I','-S','-c',prefix+m._WINDOWS_SCRIPT_BOOTSTRAP,
                           str(archive),str(path),'argument with spaces','雪'],
                          input=b'\x01',capture_output=True,cwd=tmp_path,timeout=10)
    assert result.returncode==0,result.stderr.decode('utf-8',errors='replace')
    import json
    runtime,sibling,args,paths=json.loads(result.stdout)
    assert (runtime,sibling,args)==('runtime-archive-ok','sibling-ok',['argument with spaces','雪'])
    assert str(archive) in paths and Path(paths[0]).samefile(tmp_path)
    assert '' not in paths


def test_script_flushes_incomplete_utf8_and_honours_byte_cap(tmp_path):
    path=script(tmp_path,"import os\nos.write(1,b'ab\\xe2\\x98')\n")
    runner=m.ScriptRunner(5)
    asyncio.run(runner.run(path,[],[path]))
    assert runner.output=='ab�' and not runner.truncated
    limited=m.ScriptRunner(4)
    asyncio.run(limited.run(path,[],[path]))
    assert limited.output=='ab' and limited.truncated


def test_cancel_before_start_has_no_side_effect(tmp_path):
    path=script(tmp_path,"from pathlib import Path\nPath('executed').touch()\n")
    runner=m.ScriptRunner()
    async def scenario():
        await runner.cancel()
        await runner.run(path,[],[path])
    asyncio.run(scenario())
    assert runner.cancelled and not runner.running
    assert runner.process is None and not (tmp_path/'executed').exists()


@pytest.mark.parametrize('cancel_task',[False,True])
def test_cancellation_drains_output_and_stops_descendants(tmp_path,cancel_task):
    child=script(tmp_path,"import time\nfrom pathlib import Path\np=Path('heartbeat')\n"
                 "p.write_text('ready')\nprint('descendant-ready',flush=True)\n"
                 "while True:\n p.write_text(str(time.time_ns()))\n time.sleep(.01)\n",'child.py')
    path=script(tmp_path,"import subprocess, sys, time\n"
                "subprocess.Popen([sys.executable,'child.py'])\n"
                "print('parent-ready',flush=True)\nwhile True: time.sleep(.02)\n")
    runner=m.ScriptRunner()
    async def scenario():
        task=asyncio.create_task(runner.run(path,[],[path]))
        try:
            await ready(runner,'descendant-ready')
            if cancel_task:
                task.cancel()
                with pytest.raises(asyncio.CancelledError): await asyncio.wait_for(task,5)
            else:
                await asyncio.wait_for(asyncio.gather(runner.cancel(),runner.cancel()),5)
                await asyncio.wait_for(task,2)
            assert not runner.running and runner.returncode is not None
            pulse=(tmp_path/'heartbeat').read_text()
            await asyncio.sleep(.12)
            assert (tmp_path/'heartbeat').read_text()==pulse
        finally:
            await runner.cancel()
            with contextlib.suppress(asyncio.CancelledError): await task
    asyncio.run(scenario())


def test_normal_exit_cleans_descendant_with_inherited_output(tmp_path):
    script(tmp_path,"import time\nfrom pathlib import Path\n"
           "Path('heartbeat').write_text('ready')\nPath('child-ready').touch()\nprint('descendant-ready',flush=True)\n"
           "while True:\n Path('heartbeat').write_text(str(time.time_ns()))\n time.sleep(.01)\n",'child.py')
    path=script(tmp_path,"import subprocess, sys, time\nfrom pathlib import Path\n"
                "subprocess.Popen([sys.executable,'child.py'])\n"
                "while not Path('child-ready').exists(): time.sleep(.01)\nprint('parent-done',flush=True)\n")
    runner=m.ScriptRunner()
    async def scenario():
        await asyncio.wait_for(runner.run(path,[],[path]),5)
        assert runner.returncode==0 and not runner.cancelled and not runner.running
        assert 'parent-done' in runner.output
        pulse=(tmp_path/'heartbeat').read_text()
        await asyncio.sleep(.12)
        assert (tmp_path/'heartbeat').read_text()==pulse
    asyncio.run(scenario())


@pytest.mark.skipif(os.name!='posix',reason='POSIX signal escalation')
def test_cancel_escalates_when_descendant_ignores_sigterm(tmp_path):
    script(tmp_path,"import signal,time\nfrom pathlib import Path\n"
           "signal.signal(signal.SIGTERM,signal.SIG_IGN)\nPath('heartbeat').write_text('ready')\nprint('descendant-ready',flush=True)\n"
           "while True:\n Path('heartbeat').write_text(str(time.time_ns()))\n time.sleep(.01)\n",'child.py')
    path=script(tmp_path,"import subprocess,sys,time\nsubprocess.Popen([sys.executable,'child.py'])\n"
                "while True: time.sleep(.02)\n")
    runner=m.ScriptRunner()
    async def scenario():
        task=asyncio.create_task(runner.run(path,[],[path]))
        await ready(runner,'descendant-ready')
        await asyncio.wait_for(runner.cancel(),4)
        await asyncio.wait_for(task,2)
        pulse=(tmp_path/'heartbeat').read_text()
        await asyncio.sleep(.12)
        assert (tmp_path/'heartbeat').read_text()==pulse
    asyncio.run(scenario())


def test_task_cancel_during_spawn_does_not_lose_process(tmp_path,monkeypatch):
    path=script(tmp_path,"import time\nprint('ready',flush=True)\ntime.sleep(60)\n")
    original=asyncio.create_subprocess_exec
    entered=asyncio.Event(); release=asyncio.Event()
    async def held_spawn(*args,**kwargs):
        process=await original(*args,**kwargs)
        entered.set()
        await release.wait()
        return process
    monkeypatch.setattr(asyncio,'create_subprocess_exec',held_spawn)
    runner=m.ScriptRunner()
    async def scenario():
        task=asyncio.create_task(runner.run(path,[],[path]))
        await asyncio.wait_for(entered.wait(),5)
        task.cancel(); release.set()
        with pytest.raises(asyncio.CancelledError): await asyncio.wait_for(task,5)
        assert runner.process is not None and runner.process.returncode is not None
        assert runner.cancelled and not runner.running
    asyncio.run(scenario())


def test_launch_failure_stays_inside_output_budget(tmp_path):
    path=tmp_path/'does-not-exist'/'missing.py'
    runner=m.ScriptRunner(12)
    asyncio.run(runner.run(path,[],[path]))
    assert runner.returncode==-1 and runner.truncated
    assert len(runner.output.encode())<=12 and not runner.running


@pytest.mark.skipif(os.name!='nt',reason='Native Windows launch gate')
def test_windows_job_failure_does_not_execute_script(tmp_path,monkeypatch):
    path=script(tmp_path,"from pathlib import Path\nPath('executed').touch()\n")
    def refuse(self,pid):
        raise OSError('injected job assignment failure')
    monkeypatch.setattr(m._WindowsScriptJob,'assign',refuse)
    runner=m.ScriptRunner()
    asyncio.run(asyncio.wait_for(runner.run(path,[],[path]),5))
    assert not (tmp_path/'executed').exists()
    assert runner.returncode==-1 and 'job assignment failure' in runner.output
    assert runner.process is not None and runner.process.returncode is not None


@pytest.mark.skipif(os.name!='posix',reason='POSIX deliberate process-group escape')
def test_escaped_output_holder_cannot_hang_cleanup(tmp_path):
    child=script(tmp_path,"import os,time\nfrom pathlib import Path\n"
                 "Path('escaped-pid').write_text(str(os.getpid()))\n"
                 "print('escaped-ready',flush=True)\ntime.sleep(30)\n",'child.py')
    path=script(tmp_path,"import subprocess,sys,time\nfrom pathlib import Path\n"
                "subprocess.Popen([sys.executable,'child.py'],start_new_session=True)\n"
                "while not Path('escaped-pid').exists(): time.sleep(.01)\n"
                "print('parent-done',flush=True)\n")
    runner=m.ScriptRunner()
    async def scenario():
        try:
            await asyncio.wait_for(runner.run(path,[],[path]),5)
            assert runner.returncode==0 and not runner.running
            assert 'Output pipe closed after process cleanup timed out.' in runner.output
        finally:
            # The explicitly escaped process is intentionally beyond MDBM's
            # ownership. The test is its owner and must reap its live resource.
            pid_path=tmp_path/'escaped-pid'
            if pid_path.exists():
                with contextlib.suppress(ProcessLookupError): os.kill(int(pid_path.read_text()),signal.SIGKILL)
    asyncio.run(scenario())


def test_script_output_normalizes_crlf_and_cr_without_replacement_glyphs(tmp_path):
    path=script(tmp_path,"import os\nos.write(1,b'one\\r\\ntwo\\rthree\\r')\n")
    runner=m.ScriptRunner()
    asyncio.run(runner.run(path,[],[path]))
    assert runner.returncode==0
    assert runner.output=='one\ntwo\nthree\n'


def test_script_unicode_output_uses_utf8_even_with_ascii_parent_environment(tmp_path,monkeypatch):
    path=script(tmp_path,"print('café 雪 ☃')\n")
    monkeypatch.setenv('PYTHONIOENCODING','ascii')
    runner=m.ScriptRunner()
    asyncio.run(runner.run(path,[],[path]))
    assert runner.returncode==0 and runner.output=='café 雪 ☃\n'

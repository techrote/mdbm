"""Real process-tree and inherited-pipe regressions for trusted scripts."""
import asyncio
import contextlib
import os
from pathlib import Path
import signal
import sys
import time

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

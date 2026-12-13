"""The UI owns a script immediately, including the pre-launch event-loop gap."""
import asyncio

import pytest

import mdbm as m
from test_github_remote import make_workspace


@pytest.fixture
def script_workspace(tmp_path,monkeypatch):
    path=tmp_path/'script.py'
    path.write_text("from pathlib import Path\nPath('executed').write_text('ran')\n",encoding='utf-8')
    w=make_workspace(tmp_path)
    monkeypatch.setattr(m,'allowed_scripts',lambda config:([path],[]))
    tasks=[]
    def schedule(coro):
        task=asyncio.get_running_loop().create_task(coro); tasks.append(task); return task
    monkeypatch.setattr(w,'create_task',schedule)
    return w,path,tasks


def test_second_launch_is_rejected_before_runner_gets_first_turn(script_workspace):
    w,path,tasks=script_workspace
    async def scenario():
        w.start_script(path,[])
        first=w.script_runner; task=w.script_task
        assert not first.running and not task.done() and w._script_active()
        with pytest.raises(m.MDBMError,match='already running or queued'): w.start_script(path,[])
        assert w.script_runner is first and w.script_task is task
        w.cancel_script()
        await asyncio.wait_for(asyncio.gather(*tasks),3)
        assert not (path.parent/'executed').exists() and not w._script_active()
    asyncio.run(scenario())


def test_queued_script_requires_quit_confirmation_and_can_cancel_without_execution(script_workspace):
    w,path,tasks=script_workspace
    async def scenario():
        w.start_script(path,[])
        assert any(item.command=='script.cancel' for item in w.menu_items('Scripts'))
        w.request_quit()
        assert not w.exit_requested and w.overlays[-1].title=='Script still running'
        w.overlay_action({'row':0})
        assert w.script_runner.cancelled
        await asyncio.wait_for(asyncio.gather(*tasks),3)
        assert w.exit_requested and w.clean_exit and not (path.parent/'executed').exists()
    asyncio.run(scenario())


@pytest.mark.parametrize('action',['escape','enter'])
def test_script_overlay_can_cancel_queued_invocation(script_workspace,action):
    w,path,tasks=script_workspace
    async def scenario():
        w.start_script(path,[])
        w.escape() if action=='escape' else w.overlay_accept()
        assert w.script_runner.cancelled
        await asyncio.wait_for(asyncio.gather(*tasks),3)
        assert not (path.parent/'executed').exists()
        w.escape()
        assert not w.overlays
    asyncio.run(scenario())


def test_old_quit_continuation_cannot_cancel_or_exit_new_invocation(script_workspace,monkeypatch):
    w,path,tasks=script_workspace
    async def scenario():
        w.start_script(path,[])
        first=w.script_runner; first_task=w.script_task
        entered=asyncio.Event(); release=asyncio.Event(); cancel=first.cancel
        async def delayed_cancel():
            entered.set(); await release.wait(); await cancel()
        monkeypatch.setattr(first,'cancel',delayed_cancel)
        w.cancel_script_then_quit()
        await asyncio.wait_for(entered.wait(),3)
        await first_task
        assert not w._script_active()
        w.start_script(path,[])
        current=w.script_runner
        release.set()
        await asyncio.wait_for(asyncio.gather(*tasks),3)
        assert w.script_runner is current and not current.cancelled
        assert not w.exit_requested and (path.parent/'executed').exists()
    asyncio.run(scenario())


def test_stale_allowlist_is_rejected_before_task_or_overlay(script_workspace,monkeypatch):
    w,path,tasks=script_workspace
    monkeypatch.setattr(m,'allowed_scripts',lambda config:([],[]))
    with pytest.raises(m.MDBMError,match='no longer allowlisted'): w.start_script(path,[])
    assert not tasks and not w.overlays and w.script_runner is None


def test_finished_task_does_not_keep_cancel_affordance_or_block_next_run(script_workspace):
    w,path,tasks=script_workspace
    async def scenario():
        w.start_script(path,[]); await w.script_task
        assert not w._script_active()
        assert not any(item.command=='script.cancel' for item in w.menu_items('Scripts'))
        w.start_script(path,[]); await w.script_task
        assert not w._script_active()
    asyncio.run(scenario())


def test_missing_event_loop_does_not_create_dead_script_overlay(tmp_path,monkeypatch):
    path=tmp_path/'script.py'; path.write_text('pass\n',encoding='utf-8')
    monkeypatch.setattr(m,'allowed_scripts',lambda config:([path],[]))
    w=make_workspace(tmp_path); w.start_script(path,[])
    assert not w.overlays and w.script_runner is None and w.script_task is None
    assert 'interactive event loop' in w.notice

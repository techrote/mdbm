"""Quit/root changes must account for work created during guarded async saves."""
import pytest

import mdbm as m
from test_recovery_background_lifecycle import ControlledDiskQueue, drain
from test_recovery_inventory import config


@pytest.fixture
def guarded_workspace(tmp_path):
    first=tmp_path/'first.md'; first.write_text('first disk',encoding='utf-8')
    second=tmp_path/'second.md'; second.write_text('second disk',encoding='utf-8')
    destination=tmp_path/'new-root'; destination.mkdir()
    workspace=m.Workspace(config(tmp_path),first,restore=False)
    workspace.open_path(second)
    workspace.activate_document(workspace.documents[0].id)
    queue=ControlledDiskQueue(); workspace.io_worker=queue
    try: yield workspace,queue,first,second,destination
    finally:
        workspace.io_worker=None; workspace.store.close()


def start_action(workspace,action,destination):
    if action=='quit': workspace.request_quit()
    else: workspace.change_root(destination)
    assert workspace.overlays[-1].title=='Unsaved changes'


@pytest.mark.parametrize('action',['quit','root'])
@pytest.mark.parametrize('new_work',['new_document','clean_inactive_document'])
def test_new_dirty_work_during_guarded_save_is_prompted_before_destructive_action(
        guarded_workspace,action,new_work):
    workspace,queue,first,second,destination=guarded_workspace
    workspace.doc.insert('saved first ')
    first_text=workspace.doc.text
    start_action(workspace,action,destination)
    workspace.overlay_action({'row':0})  # Save first; the disk worker has not run.
    assert workspace._pending_saves and not workspace.overlays
    if new_work=='new_document': workspace.new_document()
    else: workspace.activate_document(workspace.documents[1].id)
    workspace.doc.insert('NEW UNSAVED WORK '); fresh=workspace.doc; text=fresh.text
    drain(workspace,queue)
    assert first.read_text()==first_text
    assert second.read_text()=='second disk'
    assert workspace.files.root==first.parent and not workspace.exit_requested and not workspace._closing
    assert fresh in [state.doc for state in workspace.documents] and fresh.dirty and fresh.text==text
    assert workspace.doc is fresh and workspace.overlays[-1].title=='Unsaved changes'
    recovery=workspace.store.read_recovery(workspace.store.recovery_name,workspace.files.max_bytes)
    assert any(item['text']==text for item in recovery['documents'])
    # Cancelling the fresh prompt leaves the newly typed work and recovery intact.
    workspace.overlay_action({'row':2})
    assert not workspace.overlays and fresh.dirty
    assert workspace.files.root==first.parent and not workspace.exit_requested


@pytest.mark.parametrize('action',['quit','root'])
def test_explicit_discard_of_new_work_completes_original_intent(guarded_workspace,action):
    workspace,queue,first,_,destination=guarded_workspace
    workspace.doc.insert('saved first ')
    start_action(workspace,action,destination)
    workspace.overlay_action({'row':0})
    workspace.new_document(); workspace.doc.insert('new dirty')
    drain(workspace,queue)
    assert not workspace.exit_requested and workspace.overlays[-1].title=='Unsaved changes'
    workspace.overlay_action({'row':1})  # Newly created work is now explicitly discarded.
    drain(workspace,queue)
    assert not workspace.overlays
    if action=='quit': assert workspace.exit_requested and workspace.clean_exit
    else: assert workspace.files.root==destination and len(workspace.documents)==1
    assert not (workspace.store.directory/workspace.store.recovery_name).exists()


@pytest.mark.parametrize('action',['quit','root'])
def test_discard_approval_does_not_cover_later_edits_while_another_save_runs(guarded_workspace,action):
    workspace,queue,first,second,destination=guarded_workspace
    first_state=workspace.documents[0]; second_state=workspace.documents[1]
    first_state.doc.insert('discard candidate ')
    second_state.doc.insert('save candidate ')
    start_action(workspace,action,destination)
    workspace.overlay_action({'row':1})  # Discard only this first revision.
    assert workspace.doc is second_state.doc
    workspace.overlay_action({'row':0})  # Save second asynchronously.
    workspace.activate_document(first_state.id)
    workspace.doc.insert('NEWER MUST STAY '); newer=workspace.doc.text
    drain(workspace,queue)
    assert workspace.doc is first_state.doc and workspace.doc.text==newer and workspace.doc.dirty
    assert workspace.overlays[-1].title=='Unsaved changes'
    assert not workspace.exit_requested and workspace.files.root==first.parent
    assert first.read_text()=='first disk'
    assert second.read_text()==second_state.doc.text and not second_state.doc.dirty
    workspace.overlay_action({'row':2})
    assert first_state.doc.text==newer


@pytest.mark.parametrize('action',['quit','root'])
def test_unchanged_discard_approval_is_not_prompted_repeatedly(guarded_workspace,action):
    workspace,queue,first,_,destination=guarded_workspace
    workspace.documents[0].doc.insert('discard candidate ')
    workspace.documents[1].doc.insert('save candidate ')
    start_action(workspace,action,destination)
    workspace.overlay_action({'row':1})
    workspace.overlay_action({'row':0})
    drain(workspace,queue)
    assert not workspace.overlays and first.read_text()=='first disk'
    if action=='quit': assert workspace.exit_requested
    else: assert workspace.files.root==destination


def test_scoped_guard_rechecks_selected_revisions_without_prompting_unrelated_work(guarded_workspace):
    workspace,queue,_,_,_=guarded_workspace
    selected=workspace.documents[0]; unrelated=workspace.documents[1]
    selected.doc.insert('selected '); unrelated.doc.insert('unrelated stays ')
    completed=[]
    workspace.guard_documents([selected.id],lambda:completed.append(True))
    workspace.overlay_action({'row':0})
    workspace.activate_document(unrelated.id); unrelated.doc.insert('more unrelated ')
    drain(workspace,queue)
    assert completed==[True] and unrelated.doc.dirty and not workspace.overlays


def test_scoped_guard_reasks_changed_earlier_discard_revision(guarded_workspace):
    workspace,queue,_,_,_=guarded_workspace
    first,second=workspace.documents
    first.doc.insert('old discard '); second.doc.insert('save second ')
    completed=[]
    workspace.guard_documents([first.id,second.id],lambda:completed.append(True))
    workspace.overlay_action({'row':1}); workspace.overlay_action({'row':0})
    first.doc.insert('new first ')
    drain(workspace,queue)
    assert not completed and workspace.doc is first.doc and workspace.overlays
    workspace.overlay_action({'row':1})
    assert completed==[True]

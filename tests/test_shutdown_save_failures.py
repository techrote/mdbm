"""An accepted source Save must not disappear behind a successful recovery flush."""
import sys

import pytest

import mdbm as m
from test_recovery_inventory import config
from test_shutdown_persistence import terminal_ends, workspace, successor, fail_writes


@pytest.mark.parametrize('failure',['error','unexpected','conflict'])
@pytest.mark.parametrize('termination',['return','interrupt','error'])
def test_cli_reports_source_save_failure_discovered_during_final_drain(
        tmp_path,monkeypatch,capsys,failure,termination):
    w,source,old=workspace(tmp_path)
    if failure in ('error','unexpected'):
        error_type=m.PathError if failure=='error' else RuntimeError
        def fail(*args,**kwargs): raise error_type('source volume unavailable')
        monkeypatch.setattr(w.files,'save',fail)
        expected_source='disk'; message='source volume unavailable'
    else:
        source.write_text('external change',encoding='utf-8')
        expected_source='external change'; message='destination changed on disk'
    terminal_error=(KeyboardInterrupt() if termination=='interrupt' else
                    ValueError('terminal disconnected') if termination=='error' else None)
    terminal_ends(monkeypatch,terminal_error,before=w.save)
    monkeypatch.setattr(m,'Workspace',lambda *args,**kwargs:w)
    monkeypatch.setattr(sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr(sys.stdout,'isatty',lambda:True)
    assert m.main(['--config',str(tmp_path/'mdbm.conf')])==(130 if termination=='interrupt' else 2)
    stderr=capsys.readouterr().err
    assert stderr.count('Shutdown persistence failed')==1
    assert stderr.lower().count(message)==1
    assert source.name in stderr
    assert 'Unsaved content was retained' not in stderr
    if termination=='error': assert 'terminal disconnected' in stderr
    assert source.read_text() == expected_source and w.doc.dirty and not w._pending_saves
    reopened=successor(w)
    try:
        recovery=reopened.read_recovery('recovery.json',w.files.max_bytes)
        assert recovery['documents'][0]['text']==w.doc.text
        assert reopened.read('session.json')['active_document']==w.active_document_id
    finally: reopened.close()


def test_source_save_and_final_flush_errors_are_reported_together(tmp_path,monkeypatch):
    w,source,old=workspace(tmp_path)
    def fail(*args,**kwargs): raise m.PathError('source write failed')
    monkeypatch.setattr(w.files,'save',fail)
    attempts=fail_writes(monkeypatch,w,'both')
    terminal_ends(monkeypatch,before=w.save)
    with pytest.raises(m.MDBMError,match='Shutdown persistence failed') as error:
        w.run()
    for message in ('source write failed','recovery volume full','session volume full'):
        assert str(error.value).count(message)==1
    assert attempts==['recovery','session']
    reopened=successor(w)
    try: assert (reopened.directory/'recovery.json').read_bytes()==old
    finally: reopened.close()


def test_final_drain_reports_each_failed_document_and_acknowledges_success(tmp_path,monkeypatch):
    w,source,old=workspace(tmp_path); first=w._active_state()
    paths=[source]
    for name in ('second.md','third.md'):
        path=tmp_path/name; path.write_text(name,encoding='utf-8'); paths.append(path)
        w.open_path(path); w.doc.insert('changed ')
    states=list(w.documents); saved_text=states[1].doc.text; original=w.files.save
    def save(path,*args,**kwargs):
        if path in (paths[0],paths[2]): raise m.PathError('write failed for '+path.name)
        return original(path,*args,**kwargs)
    monkeypatch.setattr(w.files,'save',save)
    def queued():
        for state in states:
            w.activate_document(state.id); w.save()
    terminal_ends(monkeypatch,before=queued)
    with pytest.raises(m.MDBMError,match='Shutdown persistence failed') as error: w.run()
    assert str(error.value).count('write failed for')==2
    assert paths[0].read_text()=='disk' and paths[2].read_text()=='third.md'
    assert paths[1].read_text()==saved_text and not states[1].doc.dirty
    reopened=successor(w)
    try:
        documents=reopened.read_recovery('recovery.json',w.files.max_bytes)['documents']
        assert {record['document_id'] for record in documents}=={first.id,states[2].id}
        assert {record['text'] for record in documents}=={states[0].doc.text,states[2].doc.text}
    finally: reopened.close()


def test_explicit_discard_after_a_displayed_save_failure_remains_successful(tmp_path,monkeypatch):
    w,source,old=workspace(tmp_path)
    def fail(*args,**kwargs): raise m.PathError('already displayed save failure')
    monkeypatch.setattr(w.files,'save',fail)
    with pytest.raises(m.PathError,match='already displayed'): w.save()
    w.request_quit(); w.overlay_action({'row':1})
    assert w.clean_exit
    terminal_ends(monkeypatch); w.run()
    assert w._shutdown_error is None and source.read_text()=='disk'
    reopened=successor(w)
    try: assert not (reopened.directory/'recovery.json').exists()
    finally: reopened.close()


def test_final_source_save_error_is_visible_without_private_persistence(tmp_path,monkeypatch):
    source=tmp_path/'source.md'; source.write_text('disk',encoding='utf-8')
    w=m.Workspace(config(tmp_path),source,restore=False,persist=False)
    w.doc.insert('unsaved ')
    def fail(*args,**kwargs): raise m.PathError('source write unavailable')
    monkeypatch.setattr(w.files,'save',fail)
    terminal_ends(monkeypatch,before=w.save)
    with pytest.raises(m.MDBMError,match='source write unavailable'): w.run()
    assert w.store is None and w.app is None and source.read_text()=='disk'


def test_unexpected_completion_error_cannot_skip_later_save_acknowledgement(tmp_path,monkeypatch):
    w,source,old=workspace(tmp_path); saved=w.doc.text
    def broken_completion(value,error): raise RuntimeError('completion lost its context')
    def queued():
        assert w.submit_io('example-operation',lambda:None,broken_completion)
        w.save(); w.doc.insert('newer ')
    terminal_ends(monkeypatch,before=queued)
    with pytest.raises(m.MDBMError,match='completion lost its context'): w.run()
    assert source.read_text()==saved and w.doc.dirty and not w._pending_saves
    reopened=successor(w)
    try:
        record=reopened.read_recovery('recovery.json',w.files.max_bytes)['documents'][0]
        assert record['text']==w.doc.text and record['baseline']==m.hashlib.sha256(saved.encode()).hexdigest()
    finally: reopened.close()

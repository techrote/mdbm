"""Final writes report failure, retain evidence and always release ownership."""
import sys
import types

import pytest

import mdbm as m
from test_recovery_inventory import config
from test_session_startup import seed_session, workspace as deferred_workspace


def terminal_ends(monkeypatch, error=None, before=None):
    class EndedApplication:
        def __init__(self,**kwargs):
            self.output=types.SimpleNamespace(); self.is_running=False
        def invalidate(self): pass
        def run(self,**kwargs):
            if before is not None: before()
            if error is not None: raise error
    monkeypatch.setattr(m,'Application',EndedApplication)


def workspace(root):
    source=root/'source.md'; source.write_text('disk',encoding='utf-8')
    w=m.Workspace(config(root),source,restore=False)
    w.doc.insert('older '); w.persist_recovery()
    old=(w.store.directory/w.store.recovery_name).read_bytes()
    w.doc.insert('newer ')
    return w,source,old


def fail_writes(monkeypatch,w,failure):
    original=w.store.write; attempts=[]
    def write(name,record):
        component='session' if name=='session.json' else 'recovery'
        attempts.append(component)
        if failure in (component,'both'):
            raise m.MDBMError(component+' volume full')
        return original(name,record)
    monkeypatch.setattr(w.store,'write',write)
    return attempts


def successor(w):
    assert not w.store.enabled and not w.store.owns_lock and w.app is None
    assert not (w.store.directory/('lease-'+w.store.token+'.json')).exists()
    reopened=m.StateStore(w.store.directory)
    assert reopened.owns_lock
    return reopened


@pytest.mark.parametrize('failure',['recovery','session','both'])
def test_final_write_failures_attempt_both_components_and_release_owner(tmp_path,monkeypatch,failure):
    w,source,old=workspace(tmp_path); attempts=fail_writes(monkeypatch,w,failure)
    terminal_ends(monkeypatch)
    with pytest.raises(m.MDBMError,match='Shutdown persistence failed'):
        w.run()
    assert attempts==['recovery','session']
    assert source.read_text()=='disk' and w.doc.dirty
    reopened=successor(w)
    try:
        if failure in ('recovery','both'):
            assert (reopened.directory/'recovery.json').read_bytes()==old
        else:
            record=reopened.read_recovery('recovery.json',w.files.max_bytes)
            assert record['documents'][0]['text']==w.doc.text
        if failure=='recovery':
            assert reopened.read('session.json')['active_document']==w.active_document_id
        else: assert reopened.read('session.json') is None
    finally: reopened.close()


@pytest.mark.parametrize('error',[KeyboardInterrupt(),ValueError('terminal parsing failed')])
def test_final_write_failure_does_not_replace_original_terminal_exception(tmp_path,monkeypatch,error):
    w,source,old=workspace(tmp_path); attempts=fail_writes(monkeypatch,w,'both')
    terminal_ends(monkeypatch,error)
    with pytest.raises(type(error)) as raised: w.run()
    assert raised.value is error
    assert attempts==['recovery','session']
    assert 'recovery volume full' in str(w._shutdown_error)
    assert 'session volume full' in str(w._shutdown_error)
    reopened=successor(w)
    try: assert (reopened.directory/'recovery.json').read_bytes()==old
    finally: reopened.close()


def test_clean_discard_is_not_undone_when_final_session_write_fails(tmp_path,monkeypatch):
    w,source,old=workspace(tmp_path)
    w.request_quit()
    assert w.overlays[-1].title=='Unsaved changes'
    w.overlay_action({'row':1})  # Explicit Discard completes its shutdown transaction.
    assert w.clean_exit and w.doc.dirty and not (w.store.directory/'recovery.json').exists()
    attempts=fail_writes(monkeypatch,w,'session'); terminal_ends(monkeypatch)
    with pytest.raises(m.MDBMError,match='session volume full'): w.run()
    assert attempts==['session']
    reopened=successor(w)
    try:
        assert not (reopened.directory/'recovery.json').exists()
        assert source.read_text()=='disk'
    finally: reopened.close()


@pytest.mark.parametrize('termination',['return','interrupt','error'])
@pytest.mark.parametrize('failure',['recovery','session','both'])
def test_cli_reports_each_final_failure_once_and_preserves_interrupt_code(tmp_path,monkeypatch,capsys,
                                                                        termination,failure):
    w,source,old=workspace(tmp_path); fail_writes(monkeypatch,w,failure)
    error=KeyboardInterrupt() if termination=='interrupt' else ValueError('terminal parsing failed') if termination=='error' else None
    terminal_ends(monkeypatch,error)
    monkeypatch.setattr(m,'Workspace',lambda *args,**kwargs:w)
    monkeypatch.setattr(sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr(sys.stdout,'isatty',lambda:True)
    code=m.main(['--config',str(tmp_path/'mdbm.conf')])
    assert code==(130 if termination=='interrupt' else 2)
    stderr=capsys.readouterr().err
    assert stderr.count('Shutdown persistence failed')==1
    for component in ('recovery','session'):
        assert stderr.count(component+' volume full')==int(failure in (component,'both'))
    assert 'Unsaved content was retained' not in stderr
    if termination=='error': assert 'terminal parsing failed' in stderr
    reopened=successor(w); reopened.close()


@pytest.mark.parametrize('interrupted',[False,True])
def test_successful_final_write_has_no_error_and_retains_latest_text(tmp_path,monkeypatch,capsys,interrupted):
    w,source,old=workspace(tmp_path); terminal_ends(monkeypatch,KeyboardInterrupt() if interrupted else None)
    monkeypatch.setattr(m,'Workspace',lambda *args,**kwargs:w)
    monkeypatch.setattr(sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr(sys.stdout,'isatty',lambda:True)
    assert m.main(['--config',str(tmp_path/'mdbm.conf')])==(130 if interrupted else 0)
    stderr=capsys.readouterr().err
    assert 'failed' not in stderr and w._shutdown_error is None
    reopened=successor(w)
    try: assert reopened.read_recovery('recovery.json',w.files.max_bytes)['documents'][0]['text']==w.doc.text
    finally: reopened.close()


def test_cancelled_startup_finalization_retains_previous_session_and_archives(tmp_path,monkeypatch):
    saved=seed_session(tmp_path)
    previous=m.StateStore(tmp_path/'.mdbm')
    try:
        from test_recovery_storage import bundle
        previous.write(previous.recovery_name,bundle(tmp_path,['retained unsaved text']))
    finally: previous.close()
    w=deferred_workspace(tmp_path)
    retained={p.name:p.read_bytes() for p in w.store.directory.glob('recovery-*.json')}
    original=KeyboardInterrupt()
    terminal_ends(monkeypatch,original,before=w._start_startup_documents)
    with pytest.raises(KeyboardInterrupt): w.run()
    assert w._shutdown_error is None and w._active_state().placeholder
    reopened=successor(w)
    try:
        assert reopened.read('session.json')==saved
        assert {p.name:p.read_bytes() for p in reopened.directory.glob('recovery-*.json')}==retained
        assert reopened.read('recovery.json') is None
    finally: reopened.close()


def test_disabled_persistence_cannot_report_unsaved_text_as_retained(tmp_path,monkeypatch,capsys):
    w,source,old=workspace(tmp_path); w.store.close()
    terminal_ends(monkeypatch,KeyboardInterrupt())
    monkeypatch.setattr(m,'Workspace',lambda *args,**kwargs:w)
    monkeypatch.setattr(sys.stdin,'isatty',lambda:True)
    monkeypatch.setattr(sys.stdout,'isatty',lambda:True)
    assert m.main(['--config',str(tmp_path/'mdbm.conf')])==130
    stderr=capsys.readouterr().err
    assert 'persistence is unavailable' in stderr
    assert 'Unsaved content was retained' not in stderr


def test_accepted_save_is_acknowledged_before_final_recovery_captures_newer_edits(tmp_path,monkeypatch):
    w,source,old=workspace(tmp_path); saved=w.doc.text
    def pending_save():
        w.save()
        w.doc.insert('latest edit ')
    terminal_ends(monkeypatch,before=pending_save)
    w.run()
    assert source.read_text()==saved and w.doc.dirty and not w._pending_saves
    reopened=successor(w)
    try:
        document=reopened.read_recovery('recovery.json',w.files.max_bytes)['documents'][0]
        assert document['text']==w.doc.text
        assert document['baseline']==w.doc._baseline==m.hashlib.sha256(saved.encode()).hexdigest()
        assert document['fingerprint']==m.dataclasses.asdict(w.files.fingerprint(source))
    finally: reopened.close()


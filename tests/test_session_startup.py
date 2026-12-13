"""Prepare previous tabs after the first frame and preserve newer user intent."""
import contextlib
import hashlib
import threading
import time

import pytest

import mdbm as m
from test_recovery_background_lifecycle import ControlledDiskQueue, drain
from test_recovery_inventory import config


def seed_session(root, records=None, active=None):
    if records is None:
        records=[]
        for index in range(3):
            path=root/f'{index}.md'; path.write_text('saved file '+str(index),encoding='utf-8')
            records.append({'id':f'{index+1:032x}','path':str(path),'cursor':index+1,
                            'anchor':index,'memories':{'edit':{'scroll':index+3}}})
    saved={'schema':'mdbm-session/2.0','root':str(root),'documents':records,
           'active_document':active or (records[-1]['id'] if records else None)}
    store=m.StateStore(root/'.mdbm')
    try: store.write('session.json',saved)
    finally: store.close()
    return saved


def workspace(root, **kwargs):
    return m.Workspace(config(root),defer_documents=True,defer_recovery=True,**kwargs)


def test_deferred_constructor_and_first_frame_do_not_load_saved_sources(tmp_path,monkeypatch):
    seed_session(tmp_path)
    def no_load(*args,**kwargs): pytest.fail('First frame must not load saved source files or caches')
    with monkeypatch.context() as patch:
        patch.setattr(m.SafeFiles,'load',no_load)
        patch.setattr(m.GitHubClient,'cached_document',no_load)
        w=workspace(tmp_path)
        try:
            assert len(w.documents)==1 and w._active_state().placeholder
            assert w.frame(80,24).width==80
            assert w._startup_documents_plan is not None
            assert not w.overlays
        finally: w.store.close()


def test_document_preparation_is_off_controller_and_publishes_atomically(tmp_path,monkeypatch):
    saved=seed_session(tmp_path)
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    phase='controller'; calls=[]; original=w.files.load
    def load(*args,**kwargs):
        assert phase=='worker'; calls.append(args[0]); return original(*args,**kwargs)
    monkeypatch.setattr(w.files,'load',load)
    try:
        placeholder=w.doc
        w._start_startup_documents(); w._start_startup_documents(); w._start_startup_recovery()
        assert len(queue.pending)==1
        w.frame(80,24); w._cancel_obsolete_startup_documents()
        assert not w._startup_documents_cancel.is_set()
        w.persist_session()
        assert len(queue.pending)==1 and w.store.read('session.json')==saved
        phase='worker'; queue.run_next()
        assert w.doc is placeholder and len(w.documents)==1
        phase='controller'; w._poll_io()
        assert len(calls)==len(w.documents)==3
        assert w.active_document_id==saved['active_document']
        assert w.doc.path==tmp_path/'2.md' and w.doc.cursor==3 and w.doc.anchor==2
        assert w.memories[m.Tile.EDIT].scroll==5
        assert w._startup_documents_plan is None and w._startup_documents_cancel is None
        assert len(queue.pending)==1  # Recovery discovery starts only after document publication.
        drain(w,queue)
        assert not w.overlays
    finally: w.io_worker=None; w.store.close()


def test_explicit_file_launch_takes_precedence_over_saved_session(tmp_path,monkeypatch):
    seed_session(tmp_path)
    selected=tmp_path/'selected.md'; selected.write_text('explicit document',encoding='utf-8')
    w=workspace(tmp_path,path=selected); queue=ControlledDiskQueue(); w.io_worker=queue
    calls=[]; original=w.files.load
    def load(path,**kwargs): calls.append(path); return original(path,**kwargs)
    monkeypatch.setattr(w.files,'load',load)
    try:
        w._start_startup_documents(); drain(w,queue)
        assert calls==[selected]
        assert len(w.documents)==1 and w.doc.path==selected and w.doc.text=='explicit document'
        assert w._startup_recovery_active==selected
    finally: w.io_worker=None; w.store.close()


def test_legacy_session_positions_survive_deferred_preparation(tmp_path):
    source=tmp_path/'legacy.md'; source.write_text('legacy document',encoding='utf-8')
    store=m.StateStore(tmp_path/'.mdbm')
    try:
        store.write('session.json',{'schema':'mdbm-session/1.0','root':str(tmp_path),
                                   'active_file':'legacy.md','cursor':5,'anchor':2})
    finally: store.close()
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        w._start_startup_documents(); drain(w,queue)
        assert w.doc.path==source and w.doc.cursor==5 and w.doc.anchor==2
        assert w._startup_recovery_active==source
    finally: w.io_worker=None; w.store.close()


def test_saved_remote_cache_is_prepared_on_worker_with_local_tabs(tmp_path,monkeypatch):
    ident='a'*32
    location={'owner':'example','repo':'project','ref':'feature/docs',
              'path':'README.md','directory':False}
    seed_session(tmp_path,[{'id':ident,'path':None,'github_location':location}],active=ident)
    phase='controller'; calls=[]
    def cached(client,loc):
        assert phase=='worker'; calls.append(loc); return '# Cached remote source'
    monkeypatch.setattr(m.GitHubClient,'cached_document',cached)
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        assert not calls
        w._start_startup_documents()
        phase='worker'; queue.run_next()
        phase='controller'; w._poll_io(); drain(w,queue)
        assert len(calls)==1 and w.active_document_id==ident
        assert w.doc.text=='# Cached remote source' and w.doc.readonly
        assert w._active_state().github.ref=='feature/docs'
    finally: w.io_worker=None; w.github.close(); w.store.close()


def test_new_remote_launch_cancels_old_session_before_sources_load(tmp_path,monkeypatch):
    seed_session(tmp_path)
    w=workspace(tmp_path); queue=ControlledDiskQueue(); network=ControlledDiskQueue()
    w.io_worker=queue; w.github_worker=network
    loc=m.GitHubLocation('example','project','main','README.md',False)
    monkeypatch.setattr(w.github,'resolve',lambda loc:loc)
    monkeypatch.setattr(w.github,'document',lambda *args:('# Explicit remote source','network'))
    monkeypatch.setattr(w.github,'directory',lambda *args:([],'network'))
    monkeypatch.setattr(w.files,'load',lambda *args,**kwargs:pytest.fail('Old session must yield to explicit URL'))
    try:
        w._start_startup_documents(); w.open_github_location(loc)
        w._cancel_obsolete_startup_documents()
        network.run_next(); w._poll_io(network)
        drain(w,queue)
        assert w._active_state().github==loc and w.doc.text=='# Explicit remote source'
        assert not w._startup_recovery_pending and not w.overlays
    finally:
        w.io_worker=None; w.github_worker=None; w.github.close(); w.store.close()


@pytest.mark.parametrize('change',['edit','cursor','selection','new_buffer','activate','layout',
                                   'dialog','command','root','closing','shutdown'])
def test_completed_session_preparation_cannot_replace_newer_intent(tmp_path,change):
    seed_session(tmp_path)
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        w._start_startup_documents(); queue.run_next()
        if change=='edit': w.doc.insert('new typing')
        elif change=='cursor': w.doc.cursor=2
        elif change=='selection': w.doc.anchor=1
        elif change=='new_buffer': w.new_document()
        elif change=='activate': w.activate_document(w.active_document_id)
        elif change=='layout': w.set_layout('focus',m.Tile.FILESYSTEM)
        elif change=='dialog': w.info('Current intent','Keep this dialog')
        elif change=='command': w.dispatch('edit.copy')
        elif change=='root': w.files=m.SafeFiles(tmp_path.parent)
        elif change=='closing': w._closing=True
        else: w._shutting_down=True
        before=[(state,state.doc,state.doc.text) for state in w.documents]
        overlays=list(w.overlays)
        w._poll_io()
        assert [(state,state.doc,state.doc.text) for state in w.documents]==before
        assert w.overlays==overlays
        assert not w._startup_recovery_pending and not queue.pending
        assert w._startup_documents_plan is None and w._startup_documents_cancel is None
    finally: w.io_worker=None; w.store.close()


def test_input_before_worker_start_cancels_original_startup_plan(tmp_path,monkeypatch):
    seed_session(tmp_path)
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        w.doc.insert('new work')
        monkeypatch.setattr(w.files,'load',lambda *args,**kwargs:pytest.fail('Old session must not take over new work'))
        w._start_startup_documents()
        assert not queue.pending and w._startup_documents_plan is None
        assert w.doc.text.startswith('new work')
    finally: w.io_worker=None; w.store.close()


@pytest.mark.parametrize('mode',['quit_while_loading','failed_read','all_invalid','cancelled_dialog'])
def test_unedited_startup_placeholder_cannot_erase_previous_session(tmp_path,monkeypatch,mode):
    records=None
    if mode=='all_invalid':
        records=[{'id':'a'*32,'path':str(tmp_path.parent/'outside.md')}]
    seed_session(tmp_path,records)
    original=(tmp_path/'.mdbm'/'session.json').read_bytes()
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        if mode=='failed_read':
            def fail(*args,**kwargs): raise RuntimeError('injected preparation failure')
            monkeypatch.setattr(w,'_prepare_session_documents',fail)
        w._start_startup_documents()
        if mode=='quit_while_loading': w._exit()
        elif mode=='cancelled_dialog': w.info('New dialog','Session loading is no longer current')
        w._cancel_obsolete_startup_documents(); drain(w,queue)
        assert len(w.documents)==1 and w._active_state().placeholder
        w.persist_session(); drain(w,queue)
        if not w._closing: w._exit(); drain(w,queue)
        w._shutting_down=True; w.persist_session(); drain(w,queue)
        assert w.clean_exit and w.exit_requested
        assert (tmp_path/'.mdbm'/'session.json').read_bytes()==original
    finally: w.io_worker=None; w.store.close()


def test_new_document_work_releases_the_old_session_preservation_guard(tmp_path):
    saved=seed_session(tmp_path)
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        w._start_startup_documents(); w.new_document(); w.doc.insert('new draft')
        w._cancel_obsolete_startup_documents(); drain(w,queue)
        w.persist_session(); drain(w,queue)
        current=w.store.read('session.json')
        assert current!=saved and current['active_document']==w.active_document_id
        assert len(current['documents'])==2 and current['documents'][-1]['path'] is None
    finally: w.io_worker=None; w.store.close()


def test_committed_preferences_preserve_unloaded_previous_tab_metadata(tmp_path):
    saved=seed_session(tmp_path)
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        w._start_startup_documents(); w.info('Theme choice','New user intent')
        w._cancel_obsolete_startup_documents(); drain(w,queue)
        w.set_theme('restrained-monochrome'); w.persist_session(); drain(w,queue)
        current=w.store.read('session.json')
        assert current['theme']=='restrained-monochrome'
        assert current['documents']==saved['documents']
        assert current['active_document']==saved['active_document'] and current['root']==saved['root']
        assert len(w.documents)==1 and w._active_state().placeholder
    finally: w.io_worker=None; w.store.close()


def test_partial_invalid_session_keeps_valid_unique_documents(tmp_path):
    good=tmp_path/'good.md'; good.write_text('valid source',encoding='utf-8')
    bad=tmp_path/'bad.md'; bad.write_bytes(b'\xff\xfeinvalid utf8')
    records=[{'id':'a'*32,'path':str(bad)}, {'id':'b'*32,'path':str(good)},
             {'id':'c'*32,'path':str(good)}, {'id':'b'*32,'path':None},
             {'id':'d'*32,'path':str(tmp_path.parent/'outside.md')}]
    seed_session(tmp_path,records,active='b'*32)
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        w._start_startup_documents(); drain(w,queue)
        assert len(w.documents)==2 and len({state.id for state in w.documents})==2
        assert w.doc.path==good and w.doc.text=='valid source'
        assert w.documents[1].doc.path is None
        assert sum('Session document not opened:' in item for item in w.diagnostics)==2
        w.persist_session(); drain(w,queue)
        assert len(w.store.read('session.json')['documents'])==2
    finally: w.io_worker=None; w.store.close()


def test_untitled_recovery_matches_deferred_session_identity(tmp_path):
    ident='a'*32
    seed_session(tmp_path,[{'id':ident,'path':None}],active=ident)
    store=m.StateStore(tmp_path/'.mdbm'); text='unsaved untitled draft'
    try:
        store.write(store.recovery_name,{'schema':'mdbm-recovery/2.0','root':str(tmp_path),
            'active_document':ident,'documents':[{'document_id':ident,'path':None,'text':text,
                'digest':hashlib.sha256(text.encode()).hexdigest(),'baseline':hashlib.sha256(b'').hexdigest(),
                'fingerprint':None,'cursor':8,'anchor':2,'newline':'\n','bom':False}]})
    finally: store.close()
    w=workspace(tmp_path); queue=ControlledDiskQueue(); w.io_worker=queue
    try:
        w._start_startup_documents(); drain(w,queue)
        assert len(w.documents)==1 and w.active_document_id==ident and not w.doc.text
        assert w.overlays[-1].title=='Unsaved recovery found'
        w.overlay_action({'row':0}); drain(w,queue)
        assert len(w.documents)==1 and w.active_document_id==ident
        assert w.doc.text==text and w.doc.dirty and w.doc.cursor==8 and w.doc.anchor==2
        assert w.store.read_recovery(w.store.recovery_name,w.files.max_bytes)['documents'][0]['text']==text
    finally: w.io_worker=None; w.store.close()


def test_obsolete_session_read_yields_disk_worker_to_a_new_save(tmp_path,monkeypatch):
    seed_session(tmp_path)
    w=workspace(tmp_path)
    entered=threading.Event(); release=threading.Event(); saved=threading.Event(); calls=[]
    original=w.files.load
    def delayed(path,**kwargs):
        calls.append(path)
        if len(calls)==1:
            entered.set(); assert release.wait(5), 'Test did not release session source loading'
        return original(path,**kwargs)
    monkeypatch.setattr(w.files,'load',delayed)
    worker=m.SerialIOWorker(); w.io_worker=worker
    try:
        w._start_startup_documents(); assert entered.wait(5)
        w.new_document(); w.doc.insert('new source')
        target=tmp_path/'new.md'; w.perform_save(target,None,after=saved.set)
        w._cancel_obsolete_startup_documents(); release.set()
        deadline=time.monotonic()+5
        while not saved.is_set() and time.monotonic()<deadline:
            w._poll_io(); saved.wait(.005)
        assert saved.is_set() and target.read_text()=='new source'
        assert len(calls)==1 and w.doc.path==target
        assert not w.overlays and len(w.documents)==2
    finally:
        release.set(); worker.close(); w._poll_io(worker); w.io_worker=None; w.store.close()


def test_cancellable_source_read_checks_between_bounded_chunks(tmp_path,monkeypatch):
    source=tmp_path/'large.md'; source.write_bytes(b'x'*300000)
    files=m.SafeFiles(tmp_path); original=m.os.fdopen
    cancelled=threading.Event(); reads=[]
    @contextlib.contextmanager
    def wrap(fd,*args,**kwargs):
        with original(fd,*args,**kwargs) as stream:
            class Stream:
                def fileno(self): return stream.fileno()
                def read(self,size=-1):
                    reads.append(size); result=stream.read(size); cancelled.set(); return result
            yield Stream()
    monkeypatch.setattr(m.os,'fdopen',wrap)
    with pytest.raises(m.CancelledWork): files.load(source,cancelled=cancelled.is_set)
    assert reads==[65536] and source.stat().st_size==300000


def test_model_control_scan_stops_between_chunks(tmp_path,monkeypatch):
    source=tmp_path/'large.md'; source.write_bytes(b'x'*300000)
    loaded=m.SafeFiles(tmp_path).load(source)
    cancelled=threading.Event(); scanned=0
    def controls(character,*args):
        nonlocal scanned
        scanned+=1
        if scanned==65536: cancelled.set()
        return False
    monkeypatch.setattr(m,'unsafe_codepoint',controls)
    with pytest.raises(m.CancelledWork): m.DocumentModel.loaded(loaded,cancelled=cancelled.is_set)
    assert scanned==65536


def test_rejected_startup_submission_keeps_saved_metadata(tmp_path,monkeypatch):
    saved=seed_session(tmp_path)
    w=workspace(tmp_path)
    try:
        monkeypatch.setattr(w,'submit_io',lambda *args,**kwargs:False)
        w._start_startup_documents()
        assert w._startup_documents_plan is None and w._startup_documents_cancel is None
        w.persist_session()
        assert w.store.read('session.json')==saved and not w.overlays
    finally: w.store.close()

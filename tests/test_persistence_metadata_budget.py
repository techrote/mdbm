"""Disposable navigation state cannot make source/session snapshots unreadable."""
import json

import pytest

import mdbm as m
from test_recovery_inventory import config
from test_recovery_background_lifecycle import ControlledDiskQueue, drain


def encoded(value):
    return json.dumps(value,ensure_ascii=True,separators=(',',':')).encode('utf-8')


def large_collapsed(count=600):
    return {f'heading-{index}-'+'界'*200 for index in range(count)}


def workspace(root):
    source=root/'source.md'; source.write_text('disk',encoding='utf-8')
    return m.Workspace(config(root),source,restore=False)


def test_real_collapsed_heading_session_remains_readable_and_restores_document(tmp_path):
    text=''.join(f'# heading-{index}-'+'界'*200+'\n\n## child\n\n' for index in range(600))
    source=tmp_path/'source.md'; source.write_text(text,encoding='utf-8')
    w=m.Workspace(config(tmp_path),source,restore=False)
    try:
        w.parse_sync(80)
        w.contents_collapsed={heading.slug for heading in w.parsed.headings if heading.level==1}
        assert len(w.contents_collapsed)==600
        w.persist_session()
        saved=w.store.read('session.json')
        assert saved is not None, 'A session writer must not exceed its own reader budget'
        assert (w.store.directory/'session.json').stat().st_size<=1024*1024
        document=saved['documents'][0]
        assert document['id']==w.active_document_id and document['path']==str(source)
        assert 0<len(document['contents_collapsed'])<600
        assert set(document['contents_collapsed']).issubset(w.contents_collapsed)
        assert len(w.contents_collapsed)==600  # Persistence does not change live navigation.
    finally: w.store.close()
    restored=m.Workspace(config(tmp_path))
    try:
        assert restored.doc.path==source and restored.doc.text==text
        assert restored.contents_collapsed==set(document['contents_collapsed'])
    finally: restored.store.close()


def test_all_32_dirty_documents_recover_despite_large_accumulated_navigation(tmp_path):
    w=workspace(tmp_path); collapsed=large_collapsed()
    try:
        w.doc.insert('unsaved 0 '); w.contents_collapsed=set(collapsed)
        for index in range(1,m.MAX_OPEN_DOCUMENTS):
            w.new_document(); w.doc.insert('unsaved '+str(index)); w.contents_collapsed=set(collapsed)
        expected={state.id:state.doc.text for state in w.documents}
        w.persist_session(); w.persist_recovery()
        saved=w.store.read('session.json')
        recovery=w.store.read_recovery(w.store.recovery_name,w.files.max_bytes)
        assert len(saved['documents'])==len(recovery['documents'])==m.MAX_OPEN_DOCUMENTS
        assert {item['document_id']:item['text'] for item in recovery['documents']}==expected
        assert all(0<len(item['contents_collapsed'])<600 for item in recovery['documents'])
        assert all(len(state.contents_collapsed)==600 for state in w.documents)
        assert (w.store.directory/'session.json').stat().st_size<=m.SESSION_BYTES
        assert (w.store.directory/w.store.recovery_name).stat().st_size<=m.RECOVERY_MANIFEST_BYTES
    finally: w.store.close()


def test_unicode_filters_and_expanded_paths_are_bounded_without_changing_live_values(tmp_path):
    w=workspace(tmp_path)
    try:
        expanded={'.',*(f'folder-{index}-'+'界'*200 for index in range(1000))}
        query='🦊'*1024
        for memory in w.memories.values(): memory.filter=query; memory.expanded=set(expanded)
        w.persist_session(); saved=w.store.read('session.json')
        assert saved is not None
        for tile,memory in w.memories.items():
            record=saved['memories'][tile.value]
            assert record['filter'] and query.startswith(record['filter'])
            assert len(encoded(record['filter']))<=m.PERSISTED_FILTER_BYTES
            assert '.' in record['expanded'] and 0<len(record['expanded'])<len(expanded)
            assert len(encoded(record['expanded']))<=m.PERSISTED_NAVIGATION_BYTES
            assert memory.filter==query and memory.expanded==expanded
    finally: w.store.close()


def test_impossibly_long_navigation_strings_do_not_reach_json_encoder(tmp_path,monkeypatch):
    w=workspace(tmp_path)
    try:
        huge='x'*1_000_000
        w.contents_collapsed={huge,'valid-heading'}
        w.memories[m.Tile.FILESYSTEM].expanded={'.',huge,'valid-folder'}
        w.memories[m.Tile.EDIT].filter=huge
        original=m.json.dumps
        def encode(value,*args,**kwargs):
            if isinstance(value,str): assert len(value)<=4096
            return original(value,*args,**kwargs)
        monkeypatch.setattr(m.json,'dumps',encode)
        saved=w.session_data()
        assert saved['contents_collapsed']==['valid-heading']
        assert saved['memories']['filesystem']['expanded']==['.','valid-folder']
        assert len(saved['documents'][0]['memories']['edit']['filter'])<=1024
        assert w.contents_collapsed=={huge,'valid-heading'}
    finally: w.store.close()


def test_ordinary_navigation_is_preserved_exactly(tmp_path):
    w=workspace(tmp_path)
    try:
        w.contents_collapsed={'one','two','中文'}
        for memory in w.memories.values():
            memory.scroll=12; memory.scroll_x=7; memory.row=3
            memory.filter='look here 🦊'; memory.expanded={'.','中文/subfolder'}
        record=w.session_data()
        assert record['contents_collapsed']==sorted(w.contents_collapsed)
        for tile,memory in w.memories.items():
            assert record['memories'][tile.value]=={'scroll':12,'scroll_x':7,'row':3,
                'filter':'look here 🦊','expanded':sorted(memory.expanded)}
    finally: w.store.close()


@pytest.mark.parametrize('padding',['x','é','🦊'])
def test_oversized_direct_session_write_preserves_previous_valid_record(tmp_path,padding):
    store=m.StateStore(tmp_path/'state')
    previous={'schema':'mdbm-session/2.0','documents':[],'root':str(tmp_path)}
    try:
        store.write('session.json',previous)
        old=(store.directory/'session.json').read_bytes()
        with pytest.raises(m.MDBMError,match='Session metadata exceeds.*previous session retained'):
            store.write('session.json',{**previous,'oversized':padding*(1024*1024)})
        assert (store.directory/'session.json').read_bytes()==old
        assert store.read('session.json')==previous
    finally: store.close()


def test_session_write_uses_exact_ascii_escaped_boundary(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'SESSION_BYTES',256)
    store=m.StateStore(tmp_path/'state')
    try:
        record={'padding':'x'*(256-len(encoded({'padding':''})))}
        store.write('session.json',record)
        assert (store.directory/'session.json').stat().st_size==256
        with pytest.raises(m.MDBMError,match='Session metadata exceeds'):
            store.write('session.json',{'padding':record['padding']+'x'})
        assert store.read('session.json')==record
    finally: store.close()


def test_async_essential_metadata_budget_error_is_visible_and_retryable(tmp_path,monkeypatch):
    w=workspace(tmp_path); queue=ControlledDiskQueue()
    try:
        w.persist_session(); previous=(w.store.directory/'session.json').read_bytes()
        w.new_document(); w.io_worker=queue
        with monkeypatch.context() as patch:
            patch.setattr(m,'SESSION_BYTES',128)
            w.persist_session(); drain(w,queue)
        assert w.notice_error and 'Session metadata exceeds' in w.notice
        assert w._session_queued_signature is None
        assert (w.store.directory/'session.json').read_bytes()==previous
        w.persist_session(); drain(w,queue)
        assert len(w.store.read('session.json')['documents'])==2
    finally: w.io_worker=None; w.store.close()

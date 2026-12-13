"""Immutable metadata caching must preserve revision, ownership and GC checks."""
import hashlib
import json
import os
import stat

import pytest

import mdbm as m
from test_recovery_storage import bundle


@pytest.fixture
def store(tmp_path):
    store=m.StateStore(tmp_path/'state')
    yield store
    store.close()


def legacy(store,root,name='recovery.json',text='first draft'):
    record=bundle(root,[text])
    path=store.directory/name
    path.write_bytes(json.dumps(record,separators=(',',':')).encode())
    return path,record


def assert_metadata(record,text):
    assert record['documents'][0]['text'] is None
    assert record['documents'][0]['digest']==hashlib.sha256(text.encode()).hexdigest()


def freeze_revision(store,monkeypatch,name):
    # Models a platform/filesystem where an in-place same-size edit with a
    # restored mtime has the same observable descriptor metadata. A cached
    # record must still require fresh evidence of its complete byte identity.
    revision=store._recovery_revision(name)
    monkeypatch.setattr(store,'_stat_revision',lambda info:revision)
    return revision


def test_unchanged_legacy_metadata_reuses_parse_but_returns_detached_values(store,tmp_path,monkeypatch):
    text='\0é😀\\"\n'*30000
    path,_=legacy(store,tmp_path,text=text)
    metadata=store.recovery_metadata(path.name,1024*1024)
    assert_metadata(metadata,text)
    metadata['documents'][0]['path']='mutated by caller'
    metadata['documents'].append({'text':'not an archive entry'})
    def no_parse(*args,**kwargs): pytest.fail('Unchanged metadata should reuse the validated parse')
    monkeypatch.setattr(m.RecoveryJSONReader,'read',no_parse)
    current=store.recovery_metadata(path.name,1024*1024)
    assert_metadata(current,text)
    assert len(current['documents'])==1 and current['documents'][0]['path']==str(tmp_path/'0.md')
    assert store._metadata_cache_bytes<4096
    assert all(b'"text":null' in entry.encoded for entry in store._metadata_cache.values())


@pytest.mark.parametrize('change',['replace','same_size','restore_mtime','unchanged_revision'])
def test_cache_invalidates_changed_source_even_when_file_size_and_timestamps_match(
        store,tmp_path,monkeypatch,change):
    path,record=legacy(store,tmp_path)
    original_stat=path.stat()
    if change=='unchanged_revision': freeze_revision(store,monkeypatch,path.name)
    store.recovery_metadata(path.name,4096)
    replacement=bundle(tmp_path,['later draft'])
    raw=json.dumps(replacement,separators=(',',':')).encode()
    assert len(raw)==original_stat.st_size
    if change=='replace':
        staged=store.directory/'replacement.json'; staged.write_bytes(raw)
        os.utime(staged,ns=(original_stat.st_atime_ns,original_stat.st_mtime_ns))
        os.replace(staged,path)
    else:
        path.write_bytes(raw)
        if change in ('restore_mtime','unchanged_revision'):
            os.utime(path,ns=(original_stat.st_atime_ns,original_stat.st_mtime_ns))
    current=store.recovery_metadata(path.name,4096)
    assert_metadata(current,'later draft')
    assert path.read_bytes()==raw


@pytest.mark.parametrize('field',['mtime','ctime'])
def test_changed_descriptor_revision_does_not_reuse_an_old_parse(store,tmp_path,monkeypatch,field):
    path,_=legacy(store,tmp_path)
    store.recovery_metadata(path.name,4096)
    previous=path.stat()
    if field=='mtime': os.utime(path,ns=(previous.st_atime_ns,previous.st_mtime_ns+1000000000))
    elif os.name=='posix':
        os.chmod(path,stat.S_IMODE(previous.st_mode)^stat.S_IXUSR)
        if path.stat().st_ctime_ns==previous.st_ctime_ns:
            pytest.skip('Filesystem does not expose subsecond ctime changes')
    else:
        original=store._stat_revision
        monkeypatch.setattr(store,'_stat_revision',lambda info:(*original(info)[:4],original(info)[4]+1))
    calls=[]; read=m.RecoveryJSONReader.read
    def tracked(reader): calls.append(True); return read(reader)
    monkeypatch.setattr(m.RecoveryJSONReader,'read',tracked)
    assert_metadata(store.recovery_metadata(path.name,4096),'first draft')
    assert calls==[True]


@pytest.mark.parametrize('operation',['restore','discard'])
def test_same_revision_cache_cannot_authorize_a_replaced_confirmation(store,tmp_path,monkeypatch,operation):
    name='recovery-'+('a'*32)+'.json'
    path,_=legacy(store,tmp_path,name)
    freeze_revision(store,monkeypatch,name)
    inspected=store.recovery_metadata(name,store.max_recovery_bytes)
    changed=bundle(tmp_path,['later draft'])
    path.write_bytes(json.dumps(changed,separators=(',',':')).encode())
    before=path.read_bytes()
    with pytest.raises(m.MDBMError,match='changed since inspection'):
        if operation=='restore': store.read_recovery(name,store.max_recovery_bytes,expected_metadata=inspected)
        else: store.discard_recovery(name,expected_metadata=inspected)
    assert path.read_bytes()==before


def test_legacy_inline_text_integrity_is_rechecked_after_metadata_cache_hit(store,tmp_path,monkeypatch):
    path,_=legacy(store,tmp_path)
    freeze_revision(store,monkeypatch,path.name)
    metadata=store.recovery_metadata(path.name,4096)
    original=path.read_bytes()
    path.write_bytes(original.replace(b'first draft',b'later draft'))
    # Legacy metadata deliberately omits text, but the full Restore must still
    # reject content whose unchanged declared digest no longer matches.
    assert store.recovery_metadata(path.name,4096)==metadata
    with pytest.raises(m.MDBMError,match='integrity check'):
        store.read_recovery(path.name,4096,expected_metadata=metadata)
    assert b'later draft' in path.read_bytes()


def test_blob_integrity_is_rechecked_even_when_manifest_metadata_is_cached(store,tmp_path):
    store.write(store.recovery_name,bundle(tmp_path,['first draft']))
    metadata=store.recovery_metadata(store.recovery_name,4096)
    blob=store._blob_path(metadata['documents'][0]['content'])
    blob.write_bytes(b'later draft')
    assert store.recovery_metadata(store.recovery_name,4096)==metadata
    with pytest.raises(m.MDBMError,match='integrity check'):
        store.read_recovery(store.recovery_name,4096,expected_metadata=metadata)
    assert blob.read_bytes()==b'later draft'


def test_corrupt_same_revision_archive_freezes_gc_after_warm_cache(store,tmp_path,monkeypatch):
    name='recovery-'+('b'*32)+'.json'
    store.write(name,bundle(tmp_path,['retained source']))
    freeze_revision(store,monkeypatch,name)
    store.collect_recovery_garbage()  # Populate the precise GC reader-budget key.
    path=store.directory/name; raw=path.read_bytes()
    blob_names=set(item.name for item in store.directory.glob('content-*.bin'))
    orphan=store.directory/('content-'+hashlib.sha256(b'orphan').hexdigest()+'.bin')
    orphan.write_bytes(b'orphan')
    path.write_bytes(b'!'+raw[1:])
    assert store.collect_recovery_garbage()==0
    assert orphan.exists()
    assert blob_names.issubset({item.name for item in store.directory.glob('content-*.bin')})
    assert path.read_bytes()==b'!'+raw[1:]


def test_new_blob_reference_in_same_revision_manifest_is_not_collected(store,tmp_path,monkeypatch):
    name='recovery-'+('c'*32)+'.json'
    store.write(name,bundle(tmp_path,['first draft']))
    freeze_revision(store,monkeypatch,name)
    store.collect_recovery_garbage()
    path=store.directory/name; raw=path.read_bytes(); record=json.loads(raw)
    old=store._blob_path(record['documents'][0]['content'])
    new_text='later draft'; digest=hashlib.sha256(new_text.encode()).hexdigest()
    new=store._blob_path(digest); new.write_bytes(new_text.encode())
    record['documents'][0].update(content=digest,digest=digest,bytes=len(new_text.encode()))
    changed=json.dumps(record,separators=(',',':')).encode()
    assert len(changed)==len(raw)
    path.write_bytes(changed)
    store.collect_recovery_garbage()
    assert new.read_bytes()==new_text.encode() and not old.exists()
    assert store.read_recovery(name,4096)['documents'][0]['text']==new_text


@pytest.mark.parametrize('limit',['source','metadata','documents'])
def test_cached_metadata_cannot_bypass_changed_reader_budgets(store,tmp_path,monkeypatch,limit):
    name='recovery.json'; record=bundle(tmp_path,['x'*1000,'second'])
    (store.directory/name).write_bytes(json.dumps(record).encode())
    store.recovery_metadata(name,4096)
    maximum=4096
    if limit=='source': maximum=64
    elif limit=='metadata': monkeypatch.setattr(m,'RECOVERY_MANIFEST_BYTES',128)
    else: monkeypatch.setattr(m,'MAX_OPEN_DOCUMENTS',1)
    with pytest.raises(m.MDBMError,match='limit'):
        store.recovery_metadata(name,maximum)


def test_owner_lease_remains_fresh_when_its_manifest_parse_is_cached(store,tmp_path,monkeypatch):
    follower=m.StateStore(store.directory)
    try:
        name=follower.recovery_name
        follower.write(name,bundle(tmp_path,['live follower']))
        metadata=store.recovery_metadata(name,4096)
        def no_parse(*args,**kwargs): pytest.fail('Unchanged manifest should reuse its metadata parse')
        monkeypatch.setattr(m.RecoveryJSONReader,'read',no_parse)
        assert not store.can_modify_recovery(name,store.recovery_metadata(name,4096))
        lease=follower.directory/f'lease-{follower.token}.json'
        lease.write_bytes(b'{broken lease')
        assert not store.can_modify_recovery(name,store.recovery_metadata(name,4096))
        follower.close()
        assert store.can_modify_recovery(name,store.recovery_metadata(name,4096))
        assert store.recovery_metadata(name,4096)==metadata
    finally: follower.close()


def test_cache_entry_bound_and_lru_eviction(store,tmp_path,monkeypatch):
    monkeypatch.setattr(m,'RECOVERY_METADATA_CACHE_ENTRIES',3)
    names=[]
    for index in range(5):
        name='recovery-'+f'{index:032x}'+'.json'; names.append(name)
        legacy(store,tmp_path,name,text=str(index))
        store.recovery_metadata(name,4096)
    assert [key[0] for key in store._metadata_cache]==names[-3:]
    store.recovery_metadata(names[-3],4096)
    store.recovery_metadata(names[0],4096)
    assert [key[0] for key in store._metadata_cache]==[names[-1],names[-3],names[0]]
    assert store._metadata_cache_bytes==sum(len(entry.encoded) for entry in store._metadata_cache.values())
    store.close()
    assert not store._metadata_cache and store._metadata_cache_bytes==0


def test_cache_byte_budget_excludes_large_metadata_before_encoding(store,tmp_path,monkeypatch):
    monkeypatch.setattr(m,'RECOVERY_METADATA_CACHE_BYTES',20000)
    for index in range(60):
        name='recovery-'+f'{index:032x}'+'.json'
        legacy(store,tmp_path,name,text=str(index))
        store.recovery_metadata(name,4096)
    assert 0<len(store._metadata_cache)<60
    assert store._metadata_cache_bytes<=20000
    count=len(store._metadata_cache)
    record=bundle(tmp_path,['source']); record['documents'][0]['memories']={'padding':'x'*10000}
    name='recovery-'+('f'*32)+'.json'
    (store.directory/name).write_bytes(json.dumps(record).encode())
    assert store.recovery_metadata(name,4096)['documents'][0]['memories']['padding']=='x'*10000
    assert len(store._metadata_cache)==count
    assert not any(key[0]==name for key in store._metadata_cache)


@pytest.mark.parametrize('replacement',['symlink','fifo'])
def test_cached_archive_still_requires_a_safe_regular_descriptor(store,tmp_path,replacement):
    if replacement=='fifo' and not hasattr(os,'mkfifo'): pytest.skip('Named pipe creation unavailable')
    path,_=legacy(store,tmp_path)
    store.recovery_metadata(path.name,4096)
    path.unlink()
    if replacement=='fifo': os.mkfifo(path)
    else:
        try: path.symlink_to(tmp_path/'missing')
        except (OSError,NotImplementedError): pytest.skip('Symlinks unavailable')
    with pytest.raises((m.MDBMError,OSError)):
        store.recovery_metadata(path.name,4096)

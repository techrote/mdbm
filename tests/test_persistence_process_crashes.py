"""Abrupt process death leaves whole files and independent owners recoverable.

These exercise actual kernel lock release and bypass Python finally handlers.
They qualify process-crash ordering, not power-loss or hardware durability.
"""
import concurrent.futures
import hashlib
import json
import subprocess
import sys
import textwrap

import pytest

import mdbm as m
from test_recovery_storage import bundle


CRASH_CODE=73
RECOVERY_CRASH=textwrap.dedent('''
    import json,os,sys
    from pathlib import Path
    import mdbm as m
    directory,root,payload,stage=sys.argv[1:]
    store=m.StateStore(Path(directory))
    assert store.enabled and store.owns_lock
    record=json.loads(Path(payload).read_text(encoding='utf-8'))
    original=m.os.replace
    def crash():
        print(json.dumps({'stage':stage,'token':store.token}),flush=True)
        os._exit(73)
    def replace(source,destination):
        name=Path(destination).name
        target=('blob' if name.startswith('content-') else
                'manifest' if name==store.recovery_name else '')
        if stage=='before_'+target: crash()
        original(source,destination)
        if stage=='after_'+target: crash()
    m.os.replace=replace
    store.write(store.recovery_name,record)
    raise AssertionError('Crash boundary was not reached')
''')


def crash_recovery(directory,root,record,stage):
    payload=root/'candidate.json'
    payload.write_text(json.dumps(record),encoding='utf-8')
    result=subprocess.run([sys.executable,'-c',RECOVERY_CRASH,str(directory),str(root),
                           str(payload),stage],cwd=m.APP_DIR,capture_output=True,text=True,timeout=20)
    assert result.returncode==CRASH_CODE, result.stdout+'\n'+result.stderr
    evidence=json.loads(result.stdout)
    assert evidence['stage']==stage
    return evidence


def archive_identity(path):
    info=path.stat()
    return info.st_ino,info.st_size,info.st_mtime_ns,hashlib.sha256(path.read_bytes()).hexdigest()


def guard_identity(path):
    # Windows denies byte reads through another handle's locked guard range.
    info=path.stat()
    return info.st_ino,info.st_size,info.st_mtime_ns


def assert_all_recovery_blobs_reachable(store):
    needed=set()
    for path in store.directory.glob('recovery*.json'):
        record=store.read_recovery(path.name,store.max_recovery_bytes)
        for item in record['documents']:
            raw=(store.directory/('content-'+item['content']+'.bin')).read_bytes()
            assert len(raw)==item['bytes'] and hashlib.sha256(raw).hexdigest()==item['content']
            assert raw.decode('utf-8')==item['text']
            needed.add(item['content'])
    actual={path.name.removeprefix('content-').removesuffix('.bin')
            for path in store.directory.glob('content-*.bin')}
    assert actual==needed


@pytest.mark.parametrize('stage',['before_blob','after_blob','before_manifest','after_manifest'])
def test_recovery_publication_survives_abrupt_death_at_atomic_boundaries(tmp_path,stage):
    root=tmp_path/'root'; root.mkdir()
    other=tmp_path/'other'; other.mkdir()
    directory=tmp_path/'state'; store=m.StateStore(directory)
    retained_name='recovery-'+('a'*32)+'.json'
    retained_texts=['archive from another root — 猫\n']
    previous_texts=['previous completed snapshot\n']
    next_texts=['new first document — café\n','new second document — 猫\n']
    try:
        store.write(retained_name,bundle(other,retained_texts))
        store.write(store.recovery_name,bundle(root,previous_texts))
        previous=(directory/store.recovery_name).read_bytes()
        retained=archive_identity(directory/retained_name)
        guard=guard_identity(directory/'owner.guard')
    finally: store.close()
    evidence=crash_recovery(directory,root,bundle(root,next_texts),stage)
    successor=m.StateStore(directory)
    try:
        assert successor.enabled and successor.owns_lock
        assert guard_identity(directory/'owner.guard')==guard
        assert not successor.snapshot_live({'owner':{'token':evidence['token']}})
        current=successor.read_recovery('recovery.json',successor.max_recovery_bytes)
        assert [item['text'] for item in current['documents']]==(
            next_texts if stage=='after_manifest' else previous_texts)
        if stage!='after_manifest': assert (directory/'recovery.json').read_bytes()==previous
        assert archive_identity(directory/retained_name)==retained
        assert [item['text'] for item in successor.read_recovery(retained_name,
            successor.max_recovery_bytes)['documents']]==retained_texts
        successor.collect_recovery_garbage()
        assert_all_recovery_blobs_reachable(successor)
        assert archive_identity(directory/retained_name)==retained
    finally: successor.close()


@pytest.mark.parametrize('exists',[False,True])
@pytest.mark.parametrize('stage',['before','after'])
def test_source_save_is_whole_when_process_dies_around_publication(tmp_path,exists,stage):
    target=tmp_path/'source.md'; old=b'previous source\n'
    if exists: target.write_bytes(old)
    text='new source — café 猫\nnext line\n'
    code=textwrap.dedent('''
        import os,sys
        from pathlib import Path
        import mdbm as m
        root,target,text,stage=sys.argv[1:]
        files=m.SafeFiles(Path(root)); path=Path(target)
        expected=files.fingerprint(path)
        original=m.os.replace if expected is not None else m.os.link
        def publish(source,destination,*args,**kwargs):
            if Path(destination)==path and stage=='before': os._exit(73)
            result=original(source,destination,*args,**kwargs)
            if Path(destination)==path and stage=='after': os._exit(73)
            return result
        if expected is not None: m.os.replace=publish
        else: m.os.link=publish
        files.save(path,text,expected,'\\r\\n',True)
        raise AssertionError('Crash boundary was not reached')
    ''')
    result=subprocess.run([sys.executable,'-c',code,str(tmp_path),str(target),text,stage],
                          cwd=m.APP_DIR,capture_output=True,text=True,timeout=20)
    assert result.returncode==CRASH_CODE, result.stdout+'\n'+result.stderr
    if stage=='after': assert target.read_bytes()==m.codecs.BOM_UTF8+text.replace('\n','\r\n').encode('utf-8')
    elif exists: assert target.read_bytes()==old
    else: assert not target.exists()


def child_record(child):
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        pending=pool.submit(child.stdout.readline)
        try: line=pending.result(timeout=20)
        except concurrent.futures.TimeoutError:
            child.kill(); child.wait(timeout=10)
            raise AssertionError('Follower did not reach its process boundary') from None
    assert line, child.stderr.read()
    return json.loads(line)


def test_live_other_root_survives_primary_crash_reclaim_and_further_writes(tmp_path):
    root=tmp_path/'first'; root.mkdir()
    other=tmp_path/'second'; other.mkdir()
    directory=tmp_path/'state'; primary=m.StateStore(directory)
    primary.write(primary.recovery_name,bundle(root,['first root prior']))
    follower_code=textwrap.dedent('''
        import hashlib,json,sys
        from pathlib import Path
        import mdbm as m
        directory,root=sys.argv[1:]
        store=m.StateStore(Path(directory))
        assert store.enabled and not store.owns_lock
        for text in ('second root prior','second root newer'):
            record={'schema':'mdbm-recovery/2.0','root':root,'documents':[{
                'document_id':'f'*32,'path':str(Path(root)/'notes.md'),'text':text,
                'digest':hashlib.sha256(text.encode()).hexdigest(),'baseline':'0'*64}]}
            store.write(store.recovery_name,record)
            print(json.dumps({'name':store.recovery_name,'token':store.token,'text':text}),flush=True)
            assert sys.stdin.readline().strip() in ('next','close')
        store.close()
    ''')
    child=subprocess.Popen([sys.executable,'-c',follower_code,str(directory),str(other)],
                           cwd=m.APP_DIR,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE,text=True)
    successor=None
    try:
        first=child_record(child); first_identity=archive_identity(directory/first['name'])
        primary.close()
        crash_recovery(directory,root,bundle(root,['uncommitted first root']), 'before_manifest')
        successor=m.StateStore(directory)
        assert successor.owns_lock and successor.snapshot_live({'owner':{'token':first['token']}})
        assert archive_identity(directory/first['name'])==first_identity
        with pytest.raises(m.MDBMError,match='reserved this recovery slot'):
            successor.write(first['name'],bundle(root,['must not replace live second root']))
        successor.collect_recovery_garbage()
        child.stdin.write('next\n'); child.stdin.flush()
        second=child_record(child)
        assert second['name']==first['name'] and second['text']=='second root newer'
        successor.write(successor.recovery_name,bundle(root,['first root after restart']))
        for name,expected_root,expected in [('recovery.json',root,'first root after restart'),
                (second['name'],other,'second root newer')]:
            record=successor.read_recovery(name,successor.max_recovery_bytes)
            assert record['root']==str(expected_root) and record['documents'][0]['text']==expected
        successor.collect_recovery_garbage(); assert_all_recovery_blobs_reachable(successor)
        child.stdin.write('close\n'); child.stdin.flush(); child.wait(timeout=20)
        assert child.returncode==0, child.stderr.read()
        assert not successor.snapshot_live({'owner':{'token':second['token']}})
        assert successor.can_modify_recovery(second['name'],successor.recovery_metadata(
            second['name'],successor.max_recovery_bytes))
    finally:
        primary.close()
        if successor: successor.close()
        if child.poll() is None: child.kill(); child.wait(timeout=10)
        for stream in (child.stdin,child.stdout,child.stderr):
            if stream: stream.close()

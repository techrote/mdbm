"""File-specific recovery uses local path identity for selection and siblings."""
import json
import os

import pytest

import mdbm as m
from test_recovery_inventory import config
from test_recovery_storage import bundle


def seed_archive(root, schema, relative):
    for index in range(2): (root/f'{index}.md').write_text('disk',encoding='utf-8')
    record=bundle(root,['recovered first','retained sibling'])
    if relative:
        record['documents'][0]['path']='./sub/../0.md'
        record['documents'][1]['path']='1.md'
    if schema=='mdbm-recovery/1.0':
        record={**record['documents'][0],'schema':schema,'root':str(root),'timestamp':123}
    store=m.StateStore(root/'.mdbm'); name='recovery-'+('a'*32)+'.json'
    try:
        if schema=='mdbm-recovery/3.0': store.write(name,record)
        else: (store.directory/name).write_text(json.dumps(record),encoding='utf-8')
    finally: store.close()
    return name


@pytest.mark.parametrize('schema',['mdbm-recovery/1.0','mdbm-recovery/2.0','mdbm-recovery/3.0'])
@pytest.mark.parametrize('relative',[False,True])
def test_explicit_file_startup_finds_same_recovery_path_after_lexical_normalization(tmp_path,schema,relative):
    name=seed_archive(tmp_path,schema,relative)
    w=m.Workspace(config(tmp_path),tmp_path/'0.md')
    try:
        assert w.overlays and w.overlays[-1].title=='Unsaved recovery found'
        assert '1 document(s)' in w.overlays[-1].message
        w.overlay_action({'row':0})
        assert w.doc.path==tmp_path/'0.md' and w.doc.text=='recovered first'
        assert (tmp_path/'0.md').read_text()=='disk'
        assert not (w.store.directory/name).exists()
        siblings=[]
        for archive in w.store.directory.glob('recovery-*.json'):
            siblings.extend(w._recovery_records(w.store.read_recovery(archive.name,w.files.max_bytes)))
        assert [item['text'] for item in siblings]==([] if schema=='mdbm-recovery/1.0' else ['retained sibling'])
    finally: w.store.close()


@pytest.mark.parametrize('schema',['mdbm-recovery/1.0','mdbm-recovery/2.0','mdbm-recovery/3.0'])
def test_file_specific_discard_removes_normalized_selection_and_retains_only_siblings(tmp_path,schema):
    name=seed_archive(tmp_path,schema,True)
    w=m.Workspace(config(tmp_path),tmp_path/'0.md',restore=False)
    try:
        metadata=w.store.recovery_metadata(name,w.files.max_bytes)
        w._discard_recovery_snapshot(name,metadata,tmp_path/'0.md')
        assert w.doc.text=='disk' and (tmp_path/'0.md').read_text()=='disk'
        if schema=='mdbm-recovery/1.0': assert not (w.store.directory/name).exists()
        else:
            records=w._recovery_records(w.store.read_recovery(name,w.files.max_bytes))
            assert [item['text'] for item in records]==['retained sibling']
    finally: w.store.close()


@pytest.mark.skipif(os.name!='nt',reason='Windows case-insensitive native path identities')
def test_case_variant_explicit_file_matches_recovery_and_does_not_duplicate_selected_sibling(tmp_path):
    name=seed_archive(tmp_path,'mdbm-recovery/3.0',False)
    selected=tmp_path/'0.md'
    store=m.StateStore(tmp_path/'.mdbm')
    try:
        record=store.read_recovery(name,store.max_recovery_bytes)
        record['documents'][0]['path']=str(selected.with_name('0.MD'))
        store.write(name,record)
    finally: store.close()
    w=m.Workspace(config(tmp_path),selected)
    try:
        assert w.overlays and w.overlays[-1].title=='Unsaved recovery found'
        w.overlay_action({'row':0})
        assert w.doc.text=='recovered first'
        siblings=[item for archive in w.store.directory.glob('recovery-*.json')
                  for item in w._recovery_records(w.store.read_recovery(archive.name,w.files.max_bytes))]
        assert [item['text'] for item in siblings]==['retained sibling']
    finally: w.store.close()


def test_path_selection_is_lexical_and_does_not_hydrate_or_probe_sources(tmp_path,monkeypatch):
    from pathlib import Path
    def no_io(*args,**kwargs): pytest.fail('Recovery path matching must not inspect the filesystem')
    monkeypatch.setattr(Path,'resolve',no_io)
    monkeypatch.setattr(Path,'stat',no_io)
    assert m.Workspace._recovery_matches_path({'path':'./sub/../0.md'},tmp_path,tmp_path/'0.md')
    assert not m.Workspace._recovery_matches_path({'path':'../0.md'},tmp_path,tmp_path/'0.md')
    assert not m.Workspace._recovery_matches_path({'path':None},tmp_path,tmp_path/'0.md')
    assert not m.Workspace._recovery_matches_path({'path':''},tmp_path,tmp_path/'0.md')
    assert m.Workspace._recovery_matches_path({'path':None},tmp_path,None)

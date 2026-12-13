"""Root selection follows native case rules without filesystem hydration."""
import json
import os
from pathlib import Path

import pytest

import mdbm as m
from test_recovery_inventory import config
from test_recovery_path_selection import seed_archive


def case_variant_archive(root,schema):
    name=seed_archive(root,schema,False)
    path=root/'.mdbm'/name
    record=json.loads(path.read_text(encoding='utf-8'))
    record['root']=str(root).upper()
    assert record['root']!=str(root)
    path.write_text(json.dumps(record),encoding='utf-8')
    return name


@pytest.mark.parametrize('schema',['mdbm-recovery/1.0','mdbm-recovery/2.0','mdbm-recovery/3.0'])
@pytest.mark.parametrize('entry',['startup','inventory','direct'])
def test_case_insensitive_root_policy_is_shared_by_every_restore_entry(
        tmp_path,monkeypatch,schema,entry):
    name=case_variant_archive(tmp_path,schema)
    # Exercise the Windows case policy on every host; the native Windows test
    # below additionally qualifies real SafeFiles and publication behavior.
    monkeypatch.setattr(m.os.path,'normcase',lambda value:str(value).lower())
    w=m.Workspace(config(tmp_path),restore=entry=='startup')
    try:
        if entry=='startup':
            assert w.overlays and w.overlays[-1].title=='Unsaved recovery found'
            assert w.overlays[-1].actions[0][0]=='Restore'
            w.overlay_action({'row':0})
        elif entry=='inventory':
            metadata=w.store.recovery_metadata(name,w.files.max_bytes)
            w._present_recovery(name,metadata,None,inventory=True)
            assert w.overlays[-1].actions[0][0]=='Restore'
            w.overlay_action({'row':0})
        else:
            record=w.store.read_recovery(name,w.files.max_bytes)
            if schema=='mdbm-recovery/1.0': w.restore_recovery(record)
            else: w.restore_recovery_bundle(record)
        restored={state.doc.text for state in w.documents if state.doc.dirty}
        assert restored==({'recovered first'} if schema=='mdbm-recovery/1.0'
                          else {'recovered first','retained sibling'})
        assert (tmp_path/'0.md').read_text()=='disk'
    finally: w.store.close()


@pytest.mark.skipif(os.name!='nt',reason='Native Windows case-insensitive filesystem')
@pytest.mark.parametrize('schema',['mdbm-recovery/1.0','mdbm-recovery/2.0','mdbm-recovery/3.0'])
def test_native_windows_case_variant_root_can_be_published_then_restored(tmp_path,schema):
    name=seed_archive(tmp_path,schema,False)
    store=m.StateStore(tmp_path/'.mdbm')
    try:
        record=store.read_recovery(name,store.max_recovery_bytes)
        record['root']=str(tmp_path).upper()
        store.write(name,record)
    finally: store.close()
    w=m.Workspace(config(tmp_path))
    try:
        assert w.overlays and w.overlays[-1].title=='Unsaved recovery found'
        w.overlay_action({'row':0})
        assert any(state.doc.text=='recovered first' and state.doc.dirty for state in w.documents)
    finally: w.store.close()


@pytest.mark.skipif(os.name!='posix',reason='POSIX spelling preserves case-sensitive roots')
def test_posix_case_variant_root_remains_a_different_workspace(tmp_path):
    name=case_variant_archive(tmp_path,'mdbm-recovery/3.0')
    w=m.Workspace(config(tmp_path))
    try:
        assert not w.overlays
        metadata=w.store.recovery_metadata(name,w.files.max_bytes)
        w._present_recovery(name,metadata,None,inventory=True)
        assert all(label!='Restore' for label,action in w.overlays[-1].actions)
        record=w.store.read_recovery(name,w.files.max_bytes)
        with pytest.raises(m.MDBMError,match='different workspace'): w.restore_recovery_bundle(record)
        assert (w.store.directory/name).exists()
    finally: w.store.close()


def test_root_comparison_never_probes_sources_or_accepts_relative_roots(tmp_path,monkeypatch):
    def no_io(*args,**kwargs): pytest.fail('Root comparison must remain lexical')
    with monkeypatch.context() as patch:
        patch.setattr(Path,'resolve',no_io); patch.setattr(Path,'stat',no_io)
        assert m.Workspace._recovery_matches_root(str(tmp_path),tmp_path)
        for value in (None,{},'', '.',tmp_path.name,str(tmp_path)+'-other',str(tmp_path/'..')):
            assert not m.Workspace._recovery_matches_root(value,tmp_path)

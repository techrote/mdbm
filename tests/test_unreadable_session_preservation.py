"""An automatic placeholder must not erase the previous unusable session."""
import json

import pytest

import mdbm as m
from test_recovery_inventory import config


def seed(root,kind):
    directory=root/'.mdbm'; directory.mkdir()
    path=directory/'session.json'
    if kind=='truncated': raw=b'{"schema":"mdbm-session/2.0","documents":[{"path":"important.md"}]'
    elif kind=='oversized': raw=json.dumps({'schema':'mdbm-session/2.0','documents':[],
                                           'padding':'x'*(1024*1024)}).encode()
    elif kind=='unsupported': raw=json.dumps({'schema':'mdbm-session/99.0',
                                             'documents':[{'path':'important.md'}]}).encode()
    elif kind=='list': raw=b'[{"path":"important.md"}]'
    else: raw=b'null'
    path.write_bytes(raw)
    return path,raw


@pytest.mark.parametrize('kind',['truncated','oversized','unsupported','list','null'])
@pytest.mark.parametrize('deferred',[False,True])
@pytest.mark.parametrize('exit_cleanly',[False,True])
def test_untouched_placeholder_preserves_unusable_previous_session(tmp_path,kind,deferred,exit_cleanly):
    path,raw=seed(tmp_path,kind)
    w=m.Workspace(config(tmp_path),defer_documents=deferred,defer_recovery=deferred)
    try:
        assert w._active_state().placeholder
        w.persist_session()
        if exit_cleanly: w.request_quit(); assert w.clean_exit
        w._shutting_down=True; w._finish_persistence()
        assert path.read_bytes()==raw
        assert any('previous session retained' in text.lower() for text in w.diagnostics)
        assert w._shutdown_error is None
    finally: w.store.close()


@pytest.mark.parametrize('change',['theme','appearance','layout'])
def test_preferences_cannot_overwrite_unparseable_original_session(tmp_path,change):
    path,raw=seed(tmp_path,'truncated')
    w=m.Workspace(config(tmp_path),defer_documents=True,defer_recovery=True)
    try:
        if change=='theme': w._committed_theme_id='new-choice'
        elif change=='appearance': w.config.data['appearance']['motion']='reduced'
        else: w.set_layout('focus',m.Tile.VIEW)
        w.persist_session()
        assert path.read_bytes()==raw
        w.new_document(); w.persist_session()
        assert path.read_bytes()!=raw and w.store.read('session.json')['active_document']==w.active_document_id
        if change=='theme': assert w.store.read('session.json')['theme']=='new-choice'
    finally: w.store.close()


@pytest.mark.parametrize('work',['edit','document','root','open'])
def test_actual_new_workspace_work_releases_unusable_session_preservation(tmp_path,work):
    path,raw=seed(tmp_path,'oversized')
    source=tmp_path/'new.md'; source.write_text('new source',encoding='utf-8')
    w=m.Workspace(config(tmp_path),defer_documents=True,defer_recovery=True)
    try:
        if work=='edit': w.doc.insert('new work ')
        elif work=='document': w.new_document()
        elif work=='open': w.open_path(source)
        else:
            other=tmp_path/'other'; other.mkdir(); w.change_root(other)
        w.persist_session()
        saved=w.store.read('session.json')
        assert path.read_bytes()!=raw and saved is not None
        assert saved['active_document']==w.active_document_id
        assert saved['root']==str(w.files.root)
    finally: w.store.close()


@pytest.mark.parametrize('intent',['no_restore','file','directory'])
def test_explicit_fresh_launch_intent_can_replace_unusable_session(tmp_path,intent):
    path,raw=seed(tmp_path,'unsupported')
    source=tmp_path/'new.md'; source.write_text('new source',encoding='utf-8')
    target=source if intent=='file' else tmp_path if intent=='directory' else None
    w=m.Workspace(config(tmp_path),target,restore=intent!='no_restore')
    try:
        w.persist_session()
        assert path.read_bytes()!=raw
        assert w.store.read('session.json')['active_document']==w.active_document_id
    finally: w.store.close()


def test_first_run_without_a_session_can_still_persist_preferences(tmp_path):
    w=m.Workspace(config(tmp_path),defer_documents=True,defer_recovery=True)
    try:
        w._committed_theme_id='first-choice'; w.persist_session()
        assert w.store.read('session.json')['theme']=='first-choice'
    finally: w.store.close()

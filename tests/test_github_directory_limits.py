"""Directory completeness must survive filtering, cache and tree traversal."""
from pathlib import PurePosixPath

import pytest

import mdbm as m
from test_github_remote import FakeStore, make_workspace


def location(): return m.GitHubLocation('example','project','main','',True)


def capped_payload():
    return [{'type':'file','path':f'image-{index}.png'} for index in range(999)]+[
        {'type':'file','path':'README.md'}]


def test_raw_api_limit_remains_visible_after_markdown_filter_and_cache(monkeypatch):
    store=FakeStore(); client=m.GitHubClient(store); loc=location()
    monkeypatch.setattr(client,'_request_json',lambda *args:capped_payload())
    entries,source=client.directory(loc)
    assert [entry.path for entry in entries]==['README.md']
    assert 'may be incomplete' in source and client.directory_limit_reached(loc)
    restored=m.GitHubClient(store)
    monkeypatch.setattr(restored,'_request_json',lambda *args:(_ for _ in ()).throw(m.GitHubError('offline')))
    entries,source=restored.directory(loc,refresh=True)
    assert 'stale cache' in source and 'may be incomplete' in source
    assert restored.directory_limit_reached(loc)
    text=m.directory_markdown(loc,entries,512,api_limit_reached=True)
    assert '1,000' in text and 'more entries may exist' in text and len(text.encode())<=512


def test_limit_metadata_clears_after_smaller_refresh(monkeypatch):
    client=m.GitHubClient(); loc=location()
    monkeypatch.setattr(client,'_request_json',lambda *args:capped_payload())
    client.directory(loc)
    monkeypatch.setattr(client,'_request_json',lambda *args:[{'type':'file','path':'README.md'}])
    _,source=client.directory(loc,refresh=True)
    assert source=='network' and not client.directory_limit_reached(loc)


@pytest.mark.parametrize('flag',[None,1,'yes'])
def test_invalid_cached_limit_metadata_is_refetched(monkeypatch,flag):
    client=m.GitHubClient(); loc=location()
    client.cache.put(m.github_cache_key('directory',loc,''),{
        'entries':[{'path':'README.md','directory':False}],'api_limit_reached':flag})
    assert client.cached_directory(loc) is None
    monkeypatch.setattr(client,'_request_json',lambda *args:[{'type':'file','path':'README.md'}])
    entries,source=client.directory(loc)
    assert source=='network' and [entry.path for entry in entries]==['README.md']


def test_opened_directory_and_empty_filtered_listing_disclose_api_limit(tmp_path,monkeypatch):
    workspace=make_workspace(tmp_path)
    monkeypatch.setattr(workspace.github,'_request_json',lambda *args:capped_payload())
    workspace.open_github_location(location())
    assert 'more entries may exist' in workspace.doc.text and workspace.doc.readonly
    monkeypatch.setattr(workspace.github,'_request_json',lambda *args:capped_payload()[:-1]+[
        {'type':'file','path':'last.png'}])
    workspace.open_github_location(location(),refresh=True)
    assert 'among the returned entries' in workspace.doc.text
    workspace.tree_rows()
    assert '1,000' in workspace.notice and 'may' in workspace.notice


def test_filtered_api_limit_survives_saved_session_without_network(tmp_path,monkeypatch):
    first=make_workspace(tmp_path,persist=True)
    try:
        monkeypatch.setattr(first.github,'_request_json',lambda *args:capped_payload())
        first.open_github_location(location()); first.persist_session()
    finally: first.github.close(); first.store.close()
    monkeypatch.setattr(m.GitHubClient,'_request_json',lambda *args:pytest.fail('Session restore fetched remotely'))
    restored=make_workspace(tmp_path,restore=True,persist=True)
    try:
        assert restored._active_state().github==location()
        assert 'more entries may exist' in restored.doc.text and restored.doc.readonly
    finally: restored.github.close(); restored.store.close()


def test_nested_remote_tree_cannot_exceed_total_row_limit(tmp_path):
    workspace=make_workspace(tmp_path); loc=location()
    workspace._active_state().github=loc; workspace.doc.readonly=True
    expanded=workspace.memories[m.Tile.FILESYSTEM].expanded
    def listing(path,entries):
        workspace.github.cache.put(m.github_cache_key('directory',loc,path),entries)
        if path: expanded.add(workspace._tree_key(PurePosixPath('/')/path,loc))
    listing('',[{'path':'a','directory':True},{'path':'z.md','directory':False}])
    listing('a',[{'path':f'a/b{index:02d}','directory':True} for index in range(21)]+[
        {'path':'a/z.md','directory':False}])
    for index in range(21):
        path=f'a/b{index:02d}'
        listing(path,[{'path':f'{path}/{number:04d}.md','directory':False} for number in range(1000)])
    rows=workspace.tree_rows()
    assert len(rows)==20000
    assert '20,000' in workspace.notice and 'limit' in workspace.notice


def test_remote_depth_limit_is_visible_and_does_not_fetch_omitted_level(tmp_path,monkeypatch):
    workspace=make_workspace(tmp_path); loc=location()
    workspace._active_state().github=loc; workspace.doc.readonly=True
    path=''
    for _ in range(34):
        child=(path+'/' if path else '')+'d'
        workspace.github.cache.put(m.github_cache_key('directory',loc,path),[
            {'path':child,'directory':True}])
        workspace.memories[m.Tile.FILESYSTEM].expanded.add(workspace._tree_key(PurePosixPath('/')/child,loc))
        path=child
    monkeypatch.setattr(workspace.github,'_request_json',lambda *args:pytest.fail('Tree fetched below depth limit'))
    assert len(workspace.tree_rows())==33
    assert 'depth limit' in workspace.notice and '32' in workspace.notice

"""Synthetic Markdown and editable copies obey the same encoded source cap."""
import pytest

import mdbm as m
from test_github_remote import make_workspace


def remote(path=''):
    return m.GitHubLocation('example','project','main',path,True)


def escaped_listing():
    # These names stay within a common filesystem's 255-byte component cap.
    return [{'type':'dir','path':'['*246+f'{index:04d}'} for index in range(1000)]


@pytest.mark.parametrize('name',['plain.md','a b.md','[]#.md','文🙂.md','e\u0301%.md'])
@pytest.mark.parametrize('directory',[False,True])
def test_directory_budget_accounts_exactly_for_link_escaping(name,directory):
    location=remote('docs/表')
    entries=(m.GitHubEntry('docs/表/'+name,directory),)
    full=m.directory_markdown(location,entries)
    maximum=len(full.encode('utf-8'))
    assert m.directory_markdown(location,entries,maximum)==full
    assert 'Parent directory' in full and 'truncated' not in full


def test_omitted_entry_is_not_percent_encoded(monkeypatch):
    entries=(m.GitHubEntry('['*4096,True),)
    monkeypatch.setattr(m.urllib.parse,'quote',lambda *args,**kwargs:
                        pytest.fail('Oversized row was escaped before budget rejection'))
    text=m.directory_markdown(remote(),entries,256)
    assert len(text.encode())<=256 and 'listing truncated' in text
    assert 'Filesystem tree' in text


def test_directory_index_exact_boundary_and_truncated_marker():
    entries=tuple(m.GitHubEntry('界 [file] '+str(index)+'.md',False) for index in range(20))
    complete=m.directory_markdown(remote(),entries)
    size=len(complete.encode())
    assert m.directory_markdown(remote(),entries,size)==complete
    shortened=m.directory_markdown(remote(),entries,size-1)
    assert len(shortened.encode())<=size-1
    assert 'listing truncated' in shortened
    assert shortened.count('- [')<20


def test_directory_header_and_entry_counts_are_bounded():
    with pytest.raises(m.GitHubError,match='size budget'):
        m.directory_markdown(remote(),(),10)
    with pytest.raises(m.GitHubError,match='entry budget'):
        m.directory_markdown(remote(),tuple(m.GitHubEntry(str(i),True) for i in range(1001)))


def test_api_listing_expansion_stays_bounded_and_local_copy_can_save(tmp_path,monkeypatch):
    w=make_workspace(tmp_path); w.files.max_bytes=1024*1024
    listing=escaped_listing()
    assert len(m.json.dumps(listing).encode())<300000
    monkeypatch.setattr(w.github,'_request_json',lambda url,limit:listing)
    location=remote(); w.open_github_location(location)
    source=w._active_state()
    assert source.doc.readonly and source.doc.encoded_size<=w.files.max_bytes
    assert 'listing truncated' in source.doc.text
    assert len(w.github.cached_directory(location))==1000
    w.copy_github_to_local(); copy=w._active_state()
    assert copy.doc.text==source.doc.text and copy.doc.dirty and copy.github is None
    w.perform_save(tmp_path/'index-copy.md',None)
    assert not copy.doc.dirty and (tmp_path/'index-copy.md').stat().st_size<=w.files.max_bytes
    assert source.doc.readonly and not source.doc.dirty


def test_preexisting_oversized_source_is_rejected_before_copy_allocation(tmp_path,monkeypatch):
    w=make_workspace(tmp_path); w.set_document(m.DocumentModel('界界界'))
    source=w._active_state(); source.github=remote(); source.doc.readonly=True
    w.files.max_bytes=8; before=list(w.documents)
    monkeypatch.setattr(m,'DocumentModel',lambda *args,**kwargs:
                        pytest.fail('Oversized copy allocated before checking encoded source size'))
    with pytest.raises(m.MDBMError,match='local file size budget'): w.copy_github_to_local()
    assert w.documents==before and w._active_state() is source
    assert source.doc.text=='界界界' and source.doc.readonly


def test_cached_directory_session_restoration_uses_configured_budget(tmp_path,monkeypatch):
    config=m.load_config(tmp_path/'mdbm.conf',raw={
        'schema':'mdbm-config/1.0','application':{'root':str(tmp_path),
        'state_directory':str(tmp_path/'.mdbm'),'max_file_mib':1},
        'appearance':{'theme':'minimal','motion':'off'}})
    first=m.Workspace(config,restore=False)
    try:
        monkeypatch.setattr(first.github,'_request_json',lambda url,limit:escaped_listing())
        first.open_github_location(remote()); first.persist_session()
    finally:
        first.github.close(); first.store.close()
    second=m.Workspace(config,restore=True)
    try:
        assert second._active_state().github==remote()
        assert second.doc.encoded_size<=second.files.max_bytes
        assert 'listing truncated' in second.doc.text and second.doc.readonly
    finally:
        second.github.close(); second.store.close()

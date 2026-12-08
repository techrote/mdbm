"""Cache source identities, aggregate limits, and disposable-only eviction."""
import urllib.parse

import pytest

import mdbm as m
from test_github_remote import FakeStore, file_data, make_workspace


def test_cache_keys_cannot_alias_slash_reference_and_path(monkeypatch):
    client=m.GitHubClient()
    calls=[]
    def request(url,limit):
        calls.append(url)
        ref=urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)['ref'][0]
        return file_data('# '+ref)
    monkeypatch.setattr(client,'_request_json',request)
    first=m.GitHubLocation('example','project','feature/docs','README.md',False)
    second=m.GitHubLocation('example','project','feature','docs/README.md',False)
    assert client.document(first)==('# feature/docs','network')
    assert client.document(second)==('# feature','network')
    assert client.document(first)==('# feature/docs','cache')
    assert client.document(second)==('# feature','cache')
    assert len(calls)==2
    assert m.github_cache_key('directory',first,'')!=m.github_cache_key('directory',second,'docs')


def test_memory_cache_enforces_entry_and_byte_limits_on_put_and_disk_load(monkeypatch):
    store=FakeStore(); writer=m.GitHubCache(store)
    for index in range(6): writer.put(str(index),'body '+str(index))
    monkeypatch.setattr(m,'GITHUB_CACHE_ENTRIES',2)
    monkeypatch.setattr(m,'GITHUB_CACHE_MEMORY_BYTES',600)
    cache=m.GitHubCache(store)
    for index in range(6):
        assert cache.get(str(index))['body']=='body '+str(index)
        assert len(cache.memory)<=2 and cache.memory_bytes<=600
        assert cache.memory_bytes==sum(cache.memory_sizes.values())
    assert list(cache.memory)==['4','5']
    cache.get('4'); cache.put('next','new body')
    assert list(cache.memory)==['4','next']
    cache.put('large','x'*700)
    assert 'large' not in cache.memory and cache.memory_bytes<=600


def test_replacing_memory_entry_counts_bytes_once(monkeypatch):
    monkeypatch.setattr(m,'GITHUB_CACHE_MEMORY_BYTES',700)
    cache=m.GitHubCache()
    cache.put('one','x'*200); initial=cache.memory_bytes
    cache.put('one','x')
    assert cache.memory_bytes<initial and len(cache.memory)==1
    assert cache.memory_bytes==sum(cache.memory_sizes.values())


def test_disk_eviction_counts_entries_and_preserves_noncache_state(tmp_path,monkeypatch):
    store=m.StateStore(tmp_path/'.mdbm')
    try:
        protected={'session.json':'session sentinel','recovery-sentinel.json':'recovery sentinel',
                   'content-'+('a'*64)+'.bin':'recovery text','gh-unrecognized.json':'user sentinel'}
        for name,value in protected.items(): (store.directory/name).write_text(value,encoding='utf-8')
        monkeypatch.setattr(m,'GITHUB_CACHE_ENTRIES',2)
        cache=m.GitHubCache(store)
        for index in range(8): cache.put(str(index),'text '+str(index))
        assert len(list(store.directory.glob('gh-'+'?'*64+'.json')))==2
        for name,value in protected.items(): assert (store.directory/name).read_text(encoding='utf-8')==value
        assert cache.get('7')['body']=='text 7'
    finally: store.close()


def test_disk_cache_never_exceeds_aggregate_encoded_budget(tmp_path,monkeypatch):
    store=m.StateStore(tmp_path/'.mdbm')
    try:
        monkeypatch.setattr(m,'GITHUB_CACHE_DISK_BYTES',800)
        cache=m.GitHubCache(store)
        for index in range(7):
            cache.put(str(index),'x'*250)
            paths=[path for path in store.directory.iterdir() if m._GITHUB_CACHE_NAME.fullmatch(path.name)]
            assert sum(path.stat().st_size for path in paths)<=800
        cache.put('oversize','x'*801)
        assert not (store.directory/cache._name('oversize')).exists()
    finally: store.close()


def test_secondary_cache_cannot_write_or_evict_primary_entries(tmp_path,monkeypatch):
    primary=m.StateStore(tmp_path/'.mdbm'); follower=m.StateStore(tmp_path/'.mdbm')
    try:
        assert primary.owns_lock and not follower.owns_lock
        cache=m.GitHubCache(primary); cache.put('primary','retained')
        name=cache._name('primary'); before=(primary.directory/name).read_bytes()
        monkeypatch.setattr(m,'GITHUB_CACHE_ENTRIES',1)
        other=m.GitHubCache(follower); other.put('follower','secondary')
        assert (primary.directory/name).read_bytes()==before
        assert not (primary.directory/other._name('follower')).exists()
    finally: follower.close(); primary.close()


def test_cache_write_failure_does_not_fail_successful_document(tmp_path,monkeypatch):
    store=m.StateStore(tmp_path/'.mdbm')
    try:
        client=m.GitHubClient(store)
        monkeypatch.setattr(client,'_request_json',lambda *args:file_data('# Good'))
        monkeypatch.setattr(store,'write',lambda *args:(_ for _ in ()).throw(m.MDBMError('disk full')))
        loc=m.GitHubLocation('example','project','main','README.md',False)
        assert client.document(loc)==('# Good','network')
        assert client.document(loc)==('# Good','cache')
    finally: store.close()


def test_cache_link_never_overwrites_link_target(tmp_path):
    store=m.StateStore(tmp_path/'.mdbm')
    try:
        source=tmp_path/'protected.md'; source.write_text('owned text',encoding='utf-8')
        cache=m.GitHubCache(store); path=store.directory/cache._name('key')
        try: path.symlink_to(source)
        except OSError: pytest.skip('symlink creation requires native privilege')
        cache.put('key','new cache')
        assert source.read_text(encoding='utf-8')=='owned text' and path.is_symlink()
        assert cache.get('key')['body']=='new cache'
    finally: store.close()


def test_closed_cache_cannot_publish_after_owner_release():
    store=FakeStore(); cache=m.GitHubCache(store)
    cache.put('old','cached'); before=dict(store.records)
    cache.close(); cache.put('late','discarded')
    assert store.records==before and cache.get('old') is None


@pytest.mark.parametrize('damage',['digest','key','timestamp','schema'])
def test_damaged_disk_records_are_cache_misses(damage):
    store=FakeStore(); cache=m.GitHubCache(store); cache.put('key','text')
    record=store.records[cache._name('key')]
    record[damage]={'digest':'bad','key':'other','timestamp':float('nan'),'schema':'future'}[damage]
    assert m.GitHubCache(store).get('key') is None


def test_default_slash_branch_persists_and_restores_exact_source(tmp_path,monkeypatch):
    w=make_workspace(tmp_path,persist=True)
    def request(url,limit):
        if '/contents/' in url: return file_data('# Branch document')
        if '/contents' in url: return [{'type':'file','path':'README.md'}]
        return {'default_branch':'feature/docs'}
    monkeypatch.setattr(w.github,'_request_json',request)
    w.open_target('https://github.com/example/project')
    w.tree_activate(0)
    assert w._active_state().github.ref=='feature/docs'
    ident=w.active_document_id
    w.persist_session(); w.store.close()
    restored=make_workspace(tmp_path,restore=True,persist=True)
    try:
        assert restored.active_document_id==ident
        assert restored._active_state().github.ref=='feature/docs'
        assert restored._active_state().github.path=='README.md'
        assert restored.doc.text=='# Branch document' and restored.doc.readonly
    finally: restored.store.close()


@pytest.mark.parametrize('host',['github.com','raw.githubusercontent.com'])
def test_canonical_slash_ref_url_roundtrips(host):
    loc=m.GitHubLocation('example','project','feature/docs','nested/README.md',False,'section')
    url=loc.url
    if host=='raw.githubusercontent.com': url=url.replace('github.com/example/project/blob/','raw.githubusercontent.com/example/project/')
    assert m.parse_github_url(url)==loc
    assert m.parse_github_url('https://github.com/example/project/blob/feature/docs/nested/README.md',loc).key==loc.key


@pytest.mark.parametrize('kind',['blob','tree','raw','raw-host'])
@pytest.mark.parametrize('encoded_slash',['%2F','%2f'])
def test_explicit_slash_ref_is_not_overridden_by_longer_current_ref(kind,encoded_slash):
    current=m.GitHubLocation('example','project','release/docs/v2','index.md',False)
    expected=m.GitHubLocation('example','project','release/docs',
        'v2/guides' if kind=='tree' else 'v2/README.md',kind=='tree')
    if kind=='raw-host':
        url='https://raw.githubusercontent.com/example/project/release'+encoded_slash+'docs/'+expected.path
    else:
        url='https://github.com/example/project/'+kind+'/release'+encoded_slash+'docs/'+expected.path
    assert m.parse_github_url(url,current)==expected
    assert m.resolve_github_link(current,url)==expected


@pytest.mark.parametrize('url',[
    'https://github.com:invalid/example/project',
    'https://github.com/example/project/blob/main/README.md\n',
    'https://github.com/example/project/blob/main/%C2%85README.md',
    'https://github.com/example/project/blob/main/README.md#%E2%80%AEspoof',
])
def test_malformed_ports_and_hidden_controls_are_rejected(url):
    with pytest.raises(m.GitHubError): m.parse_github_url(url)

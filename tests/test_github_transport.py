"""Exercise real transport validation with bounded deterministic HTTP streams."""
import http.client
import io
import json
import urllib.error
from email.message import Message

import pytest

import mdbm as m
from test_github_remote import file_data


class Response(io.BytesIO):
    def __init__(self, body=b'', headers=None, error=None):
        super().__init__(body); self.headers=headers or {}; self.error=error; self.reads=[]
    def read1(self,size):
        self.reads.append(size)
        if self.error: raise self.error
        return super().read1(size)


def install_response(monkeypatch,response):
    requests=[]; handlers=[]
    class Opener:
        def open(self,request,timeout):
            requests.append((request,timeout))
            return response
    def build(*provided): handlers.extend(provided); return Opener()
    monkeypatch.setattr(m.urllib.request,'build_opener',build)
    return requests,handlers


def test_transport_uses_public_get_without_credentials_and_blocks_redirects(monkeypatch):
    response=Response(b'{"ok":true}')
    requests,handlers=install_response(monkeypatch,response)
    client=m.GitHubClient(timeout=2)
    assert client._request_json('https://api.github.com/repos/example/project',512)=={'ok':True}
    request,timeout=requests[0]
    assert request.get_method()=='GET' and timeout==2
    assert not any(key.casefold() in ('authorization','cookie') for key in request.headers)
    with pytest.raises(m.GitHubError,match='redirects'):
        handlers[0].redirect_request(request,None,302,'redirect',{},'https://other.example/')
    assert response.closed


@pytest.mark.parametrize('url',[
    'http://api.github.com/repos/example/project',
    'https://other.example/repos/example/project',
    'https://token@api.github.com/repos/example/project',
    'https://api.github.com:444/repos/example/project',
    'https://api.github.com:bad/repos/example/project',
    'https://api.github.com/repos/example/project#fragment',
    'https://api.github.com/user',
    'https://api.github.com/repos/example/project\n',
])
def test_transport_rejects_unapproved_request_urls_before_open(monkeypatch,url):
    monkeypatch.setattr(m.urllib.request,'build_opener',lambda *args:pytest.fail('unapproved request'))
    with pytest.raises(m.GitHubError,match='rejected'): m.GitHubClient()._request_json(url,512)


@pytest.mark.parametrize('headers',[{}, {'Content-Length':'9000'}])
def test_transport_limits_body_with_or_without_content_length(monkeypatch,headers):
    response=Response(b'x'*513,headers)
    install_response(monkeypatch,response)
    with pytest.raises(m.GitHubError,match='size budget'):
        m.GitHubClient()._request_json('https://api.github.com/repos/example/project',512)
    if headers: assert not response.reads
    else: assert max(response.reads)<=513
    assert response.closed


@pytest.mark.parametrize('failure',[
    OSError('connection reset'),
    http.client.IncompleteRead(b'partial',100),
    urllib.error.URLError('offline'),
])
def test_interrupted_response_uses_valid_stale_cache(monkeypatch,failure):
    client=m.GitHubClient()
    loc=m.GitHubLocation('example','project','main','README.md',False)
    client.cache.put(m.github_cache_key('document',loc,loc.path),'# Retained')
    install_response(monkeypatch,Response(error=failure))
    assert client.document(loc,refresh=True)==('# Retained','stale cache')


def test_excessive_json_nesting_is_reported_as_transport_failure(monkeypatch):
    install_response(monkeypatch,Response(b'['*4000+b'0'+b']'*4000))
    with pytest.raises(m.GitHubError,match='Cannot read GitHub API|nesting budget'):
        m.GitHubClient()._request_json('https://api.github.com/repos/example/project',10000)


def test_response_progress_cannot_extend_deadline_indefinitely(monkeypatch):
    class SlowResponse(Response):
        def read1(self,size): return b' '
    response=SlowResponse(); install_response(monkeypatch,response)
    clock=iter([0.,0.,3.])
    monkeypatch.setattr(m.time,'monotonic',lambda:next(clock))
    with pytest.raises(m.GitHubError,match='timed out'):
        m.GitHubClient(timeout=2)._request_json('https://api.github.com/repos/example/project',100)
    assert response.closed


def test_default_tls_context_setup_consumes_overall_deadline_before_dns(monkeypatch):
    # Default certificate loading can be relatively slow on Windows. Advance
    # only a controlled clock instead of requiring host setup to finish in a
    # short wall-clock window; an expired setup must never start a connection.
    context=m.ssl._create_default_https_context()
    clock=[0.]; contexts=[]
    def slow_context(*args,**kwargs):
        clock[0]+=3.; contexts.append(context)
        return context
    monkeypatch.setattr(m.ssl,'_create_default_https_context',slow_context)
    monkeypatch.setattr(m.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(m.urllib.request,'getproxies',lambda:{})
    monkeypatch.setattr(m.socket,'getaddrinfo',lambda *args,**kwargs:
                        pytest.fail('Expired request reached DNS'))
    client=m.GitHubClient(timeout=2)
    try:
        with pytest.raises(m.GitHubError,match='timed out'):
            client._request_json('https://api.github.com/repos/example/project',100)
    finally: client.close()
    assert contexts and not client._requests


@pytest.mark.parametrize('bad_body',[{'wrong':'shape'},'\ud800'])
def test_semantically_invalid_document_cache_refetches_instead_of_poisoning_reads(monkeypatch,bad_body):
    client=m.GitHubClient()
    loc=m.GitHubLocation('example','project','main','README.md',False)
    client.cache.put(m.github_cache_key('document',loc,loc.path),bad_body)
    assert client.cached_document(loc) is None
    response=Response(json.dumps(file_data('# Repaired')).encode())
    requests,_=install_response(monkeypatch,response)
    assert client.document(loc)==('# Repaired','network') and len(requests)==1


@pytest.mark.parametrize('branch',['','/main','../other',None,13])
def test_invalid_default_branch_cache_recovers_with_current_metadata(monkeypatch,branch):
    client=m.GitHubClient(); loc=m.GitHubLocation('example','project')
    client.cache.put(m.github_cache_key('default',loc),{'default_branch':branch})
    install_response(monkeypatch,Response(b'{"default_branch":"feature/docs"}'))
    assert client.resolve(loc).ref=='feature/docs'


def test_cached_directory_cannot_exceed_entry_limit_or_escape_requested_directory(monkeypatch):
    client=m.GitHubClient(); loc=m.GitHubLocation('example','project','main')
    key=m.github_cache_key('directory',loc,'docs')
    for body in ([{'path':'../evil.md','directory':False}],
                 [{'path':'docs/a.md','directory':False}]*1001,
                 [{'path':'docs/a.md','directory':False}]*2):
        client.cache.put(key,body)
        assert client.cached_directory(loc,'docs') is None
    install_response(monkeypatch,Response(b'[{"type":"file","path":"docs/safe.md"}]'))
    rows,source=client.directory(loc,'docs')
    assert source=='network' and [entry.path for entry in rows]==['docs/safe.md']


def test_excessive_json_structure_is_rejected_before_directory_processing(monkeypatch):
    install_response(monkeypatch,Response(b'['+b'0,'*100000+b'0]'))
    with pytest.raises(m.GitHubError,match='structure budget'):
        m.GitHubClient()._request_json('https://api.github.com/repos/example/project',300000)


def test_non_ascii_base64_failure_retains_valid_cached_document(monkeypatch):
    client=m.GitHubClient(); loc=m.GitHubLocation('example','project','main','README.md',False)
    client.cache.put(m.github_cache_key('document',loc,loc.path),'# Retained')
    malformed={'type':'file','encoding':'base64','content':'\ud800','size':1}
    install_response(monkeypatch,Response(json.dumps(malformed).encode()))
    assert client.document(loc,refresh=True)==('# Retained','stale cache')


def test_complete_json_in_truncated_http_response_is_not_accepted(monkeypatch):
    class Socket:
        def makefile(self, *args, **kwargs):
            return io.BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{}')
    response=http.client.HTTPResponse(Socket()); response.begin()
    install_response(monkeypatch,response)
    with pytest.raises(m.GitHubError,match='incomplete'):
        m.GitHubClient()._request_json('https://api.github.com/repos/example/project',512)
    assert response.closed


@pytest.mark.parametrize('headers',[
    [('Content-Length','-2')],
    [('Content-Length','+2')],
    [('Content-Length','2'),('Content-Length','3')],
    [('Content-Length','2'),('Transfer-Encoding','chunked')],
    [('Transfer-Encoding','gzip')],
])
def test_invalid_or_ambiguous_response_framing_is_rejected_before_body(monkeypatch,headers):
    message=Message()
    for key,value in headers: message[key]=value
    response=Response(b'{}',message); install_response(monkeypatch,response)
    with pytest.raises(m.GitHubError,match='framing'):
        m.GitHubClient()._request_json('https://api.github.com/repos/example/project',512)
    assert not response.reads and response.closed


def test_duplicate_identical_content_lengths_are_accepted(monkeypatch):
    message=Message(); message['Content-Length']='2'; message['Content-Length']='2'
    response=Response(b'{}',message); install_response(monkeypatch,response)
    assert m.GitHubClient()._request_json('https://api.github.com/repos/example/project',512)=={}


def test_rejected_redirect_and_error_response_streams_are_closed(monkeypatch):
    response=Response(b'{}'); _,handlers=install_response(monkeypatch,response)
    client=m.GitHubClient()
    client._request_json('https://api.github.com/repos/example/project',512)
    redirected=io.BytesIO(b'ignored')
    with pytest.raises(m.GitHubError,match='redirects'):
        handlers[0].redirect_request(None,redirected,302,'redirect',{},'https://other.example/')
    assert redirected.closed
    body=io.BytesIO(b'ignored')
    error=urllib.error.HTTPError('https://api.github.com/repos/example/project',403,'Forbidden',{},body)
    class Opener:
        def open(self,*args,**kwargs): raise error
    monkeypatch.setattr(m.urllib.request,'build_opener',lambda *args:Opener())
    with pytest.raises(m.GitHubError,match='rate-limited'):
        client._request_json('https://api.github.com/repos/example/project',512)
    assert body.closed

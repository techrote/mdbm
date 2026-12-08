"""Real socket/header reads exercise cancellation before a JSON body exists."""
import contextlib
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import mdbm as m


@contextlib.contextmanager
def local_transport(monkeypatch, respond, *, proxy=False, handshake=None):
    """Keep HTTP I/O real while replacing only TLS with a loopback test socket."""
    listener=socket.socket(); listener.bind(('127.0.0.1',0)); listener.listen(1)
    listener.settimeout(3)
    address=listener.getsockname(); stop=threading.Event()
    failures=[]; requests=[]

    def read_headers(connection):
        request=bytearray()
        while b'\r\n\r\n' not in request:
            block=connection.recv(4096)
            if not block: return None
            request.extend(block)
        requests.append(bytes(request))
        return request

    def serve():
        try:
            connection,_=listener.accept()
            with connection:
                connection.settimeout(3)
                if read_headers(connection) is None: return
                if proxy:
                    connection.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
                    if read_headers(connection) is None: return
                respond(connection,stop)
        except (OSError,TimeoutError):
            pass  # Cancellation intentionally closes the connection.
        except Exception as exc:
            failures.append(exc)

    def lookup(host,port,*args,**kwargs):
        assert (host,port)==(('proxy.invalid',8080) if proxy else ('api.github.com',443))
        return [(socket.AF_INET,socket.SOCK_STREAM,6,'',address)]

    class PlainTLS(socket.socket):
        def do_handshake(self):
            if handshake is not None: handshake(self)

    def wrap(context,stream,*,server_hostname=None,**kwargs):
        # The production connection must still construct a verified context
        # and use the API authority for hostname validation.
        assert context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED
        assert server_hostname=='api.github.com'
        assert kwargs.get('do_handshake_on_connect') is False
        timeout=stream.gettimeout()
        result=PlainTLS(fileno=stream.detach()); result.settimeout(timeout)
        return result

    monkeypatch.setattr(socket,'getaddrinfo',lookup)
    monkeypatch.setattr(ssl.SSLContext,'wrap_socket',wrap)
    monkeypatch.setattr(m.urllib.request,'getproxies',lambda:
        {'https':'http://proxy-user:proxy-password@proxy.invalid:8080'} if proxy else {})
    server=threading.Thread(target=serve,daemon=True); server.start()
    try:
        yield stop,requests
    finally:
        stop.set(); listener.close(); server.join(4)
    assert not server.is_alive() and not failures


def request_thread(function):
    done=threading.Event(); outcome=[]
    def request():
        try: outcome.append(function())
        except Exception as exc: outcome.append(exc)
        finally: done.set()
    thread=threading.Thread(target=request,daemon=True); thread.start()
    return thread,done,outcome


@pytest.mark.parametrize('shutdown_wakes_read',[True,False])
def test_trickling_response_headers_cannot_extend_request_deadline(monkeypatch,shutdown_wakes_read):
    if not shutdown_wakes_read:
        monkeypatch.setattr(m._GitHubRequestGuard,'_shutdown',staticmethod(lambda stream:None))
    headers=threading.Event()
    def respond(connection,stop):
        connection.sendall(b'HTTP/1.1 200 OK\r\nX-Trickle: '); headers.set()
        while not stop.wait(.03): connection.sendall(b'x')
    # Certificate-store loading is part of the production overall deadline,
    # and can exceed 250 ms on a cold Windows host. This test measures the
    # partial-header phase, so establish it before arming the short deadline.
    # A separate clock-driven test covers time spent in TLS context creation.
    client=m.GitHubClient(timeout=5)
    with local_transport(monkeypatch,respond) as (stop,_):
        thread,done,outcome=request_thread(
            lambda:client._request_json('https://api.github.com/repos/example/project',512))
        try:
            assert headers.wait(2), outcome
            with client._request_lock:
                guard,=client._requests
            with guard.lock:
                assert not guard.reason and not guard.finished
                guard.timer.cancel()
                guard.deadline=time.monotonic()+.25
                guard.timer=threading.Timer(.25,guard.cancel,args=('GitHub response timed out.',))
                guard.timer.daemon=True
            guard.timer.start()
            assert done.wait(1.5), 'Progressing headers extended the overall deadline'
            assert isinstance(outcome[0],m.GitHubError) and 'timed out' in str(outcome[0])
        finally:
            client.close(); stop.set(); thread.join(3)
    assert not thread.is_alive()


@pytest.mark.parametrize('shutdown_wakes_read',[True,False])
def test_close_interrupts_blocked_body_without_returning_stale_cache(monkeypatch,shutdown_wakes_read):
    if not shutdown_wakes_read:
        monkeypatch.setattr(m._GitHubRequestGuard,'_shutdown',staticmethod(lambda stream:None))
    body=threading.Event(); blocked=threading.Event(); received=0
    original=m.http.client.HTTPResponse.read1
    def observed_read(response,size):
        nonlocal received
        if received>=2: blocked.set()
        chunk=original(response,size); received+=len(chunk)
        return chunk
    monkeypatch.setattr(m.http.client.HTTPResponse,'read1',observed_read)
    def respond(connection,stop):
        connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"')
        body.set(); stop.wait(4)
    client=m.GitHubClient(timeout=5)
    loc=m.GitHubLocation('example','project','main','README.md',False)
    client.cache.put(m.github_cache_key('document',loc,loc.path),'# retained')
    with local_transport(monkeypatch,respond) as (stop,_):
        thread,done,outcome=request_thread(lambda:client.document(loc,refresh=True))
        try:
            assert body.wait(2)
            assert blocked.wait(2)
            started=time.monotonic(); client.close()
            assert done.wait(1), 'Close left the network worker blocked on a body read'
            assert time.monotonic()-started<1.5
            assert isinstance(outcome[0],m.GitHubError) and 'closed' in str(outcome[0])
        finally:
            stop.set(); client.close(); thread.join(3)
    assert not thread.is_alive()


@pytest.mark.parametrize('shutdown_wakes_read',[True,False])
def test_close_interrupts_tls_handshake_before_any_http_request(monkeypatch,shutdown_wakes_read):
    if not shutdown_wakes_read:
        monkeypatch.setattr(m._GitHubRequestGuard,'_shutdown',staticmethod(lambda stream:None))
    entered=threading.Event()
    def handshake(stream):
        entered.set(); stream.recv(1)
    client=m.GitHubClient(timeout=5)
    with local_transport(monkeypatch,lambda *args:None,handshake=handshake) as (stop,requests):
        thread,done,outcome=request_thread(
            lambda:client._request_json('https://api.github.com/repos/example/project',512))
        try:
            assert entered.wait(2); client.close()
            assert done.wait(1), 'Close left the worker inside the TLS handshake'
            assert isinstance(outcome[0],m.GitHubError) and 'closed' in str(outcome[0])
        finally:
            stop.set(); client.close(); thread.join(3)
    assert not requests and not thread.is_alive()


def test_proxy_credentials_stay_on_connect_and_api_tls_uses_original_authority(monkeypatch):
    def respond(connection,stop):
        connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}')
    client=m.GitHubClient(timeout=2)
    with local_transport(monkeypatch,respond,proxy=True) as (_,requests):
        try:
            assert client._request_json('https://api.github.com/repos/example/project',512)=={}
        finally: client.close()
    assert len(requests)==2 and requests[0].startswith(b'CONNECT api.github.com:443 ')
    assert b'proxy-authorization: basic ' in requests[0].lower()
    assert requests[1].startswith(b'GET /repos/example/project ')
    assert b'authorization:' not in requests[1].lower() and b'cookie:' not in requests[1].lower()


@pytest.mark.parametrize('chunked',[False,True])
def test_response_survives_idle_intervals_between_partial_reads(monkeypatch,chunked):
    def respond(connection,stop):
        if chunked:
            connection.sendall(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\n{"n":\r\n')
        else:
            connection.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 7\r\n\r\n{"n":')
        assert not stop.wait(.35)
        connection.sendall(b'2\r\n1}\r\n0\r\n\r\n' if chunked else b'1}')
    client=m.GitHubClient(timeout=2)
    with local_transport(monkeypatch,respond):
        try:
            assert client._request_json('https://api.github.com/repos/example/project',512)=={'n':1}
        finally: client.close()


def test_cancel_interrupts_full_send_buffer_without_shutdown_wakeup(monkeypatch):
    sender,receiver=socket.socketpair(); sender.setblocking(False)
    sender.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,4096)
    receiver.setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,4096)
    guard=m._GitHubRequestGuard(5); guard.attach(sender)
    monkeypatch.setattr(guard,'_shutdown',lambda stream:None)
    waiting=threading.Event(); original=guard.wait
    def wait(stream,*,writing=False):
        assert writing; waiting.set(); original(stream,writing=writing)
    monkeypatch.setattr(guard,'wait',wait)
    def fill_send_buffer():
        # Windows socketpair uses TCP; the peer's initial advertised window can
        # accept more than 1 MiB even after shrinking SO_RCVBUF. Keep the
        # allocation small and send bounded chunks until actual backpressure.
        stream=m._GitHubSocket(sender,guard); chunk=b'x'*65536; sent=0
        while sent<64*1024*1024:
            stream.sendall(chunk); sent+=len(chunk)
        return sent
    thread,done,outcome=request_thread(fill_send_buffer)
    try:
        assert waiting.wait(2), ('Probe did not reach backpressure',outcome)
        guard.cancel('GitHub client is closed.')
        assert done.wait(1)
        assert isinstance(outcome[0],m.GitHubError) and 'closed' in str(outcome[0])
    finally:
        guard.cancel('GitHub client is closed.'); guard.finish()
        sender.close(); receiver.close(); thread.join(3)
    assert not thread.is_alive()


def test_tls_partial_send_preserves_unsent_bytes_when_tls_requests_reads(monkeypatch):
    guard=m._GitHubRequestGuard(2); attempts=[]; waits=[]
    script=iter([ssl.SSLWantReadError(),2,ssl.SSLWantWriteError(),3,BlockingIOError(),1])
    class Stream:
        def send(self,buffer,flags):
            attempts.append(bytes(buffer)); outcome=next(script)
            if isinstance(outcome,Exception): raise outcome
            return outcome
    monkeypatch.setattr(guard,'wait',lambda stream,*,writing=False:waits.append(writing))
    try: m._GitHubSocket(Stream(),guard).sendall(b'abcdef')
    finally: guard.finish()
    assert attempts==[b'abcdef',b'abcdef',b'cdef',b'cdef',b'f',b'f']
    assert waits==[False,True,True]


def test_tls_read_can_request_write_readiness_before_returning_plaintext(monkeypatch):
    guard=m._GitHubRequestGuard(2); waits=[]
    script=iter([ssl.SSLWantWriteError(),ssl.SSLWantReadError(),b'plaintext'])
    def read():
        outcome=next(script)
        if isinstance(outcome,Exception): raise outcome
        return outcome
    monkeypatch.setattr(guard,'wait',lambda stream,*,writing=False:waits.append(writing))
    try: assert guard.io(object(),read)==b'plaintext'
    finally: guard.finish()
    assert waits==[True,False]


def test_resolver_completion_after_close_cannot_start_connection(monkeypatch):
    entered=threading.Event(); release=threading.Event()
    def lookup(*args,**kwargs):
        entered.set(); assert release.wait(3)
        return [(socket.AF_INET,socket.SOCK_STREAM,6,'',('127.0.0.1',9))]
    monkeypatch.setattr(socket,'getaddrinfo',lookup)
    monkeypatch.setattr(m.urllib.request,'getproxies',lambda:{})
    client=m.GitHubClient(timeout=2)
    thread,done,outcome=request_thread(
        lambda:client._request_json('https://api.github.com/repos/example/project',512))
    try:
        assert entered.wait(2); client.close(); release.set()
        assert done.wait(1)
        assert isinstance(outcome[0],m.GitHubError) and 'closed' in str(outcome[0])
        assert not client._requests
    finally: release.set(); client.close(); thread.join(3)
    assert not thread.is_alive()


def test_close_during_cache_validation_cannot_return_fresh_success(monkeypatch):
    entered=threading.Event(); release=threading.Event()
    client=m.GitHubClient()
    loc=m.GitHubLocation('example','project','main','README.md',False)
    client.cache.put(m.github_cache_key('document',loc,loc.path),'# retained')
    def validate(body):
        entered.set(); assert release.wait(3)
    monkeypatch.setattr(client,'_validate_document',validate)
    thread,done,outcome=request_thread(lambda:client.document(loc))
    try:
        assert entered.wait(2); client.close(); release.set()
        assert done.wait(1)
        assert isinstance(outcome[0],m.GitHubError) and 'closed' in str(outcome[0])
    finally: release.set(); client.close(); thread.join(3)
    assert not thread.is_alive()


def test_blocked_host_resolver_does_not_hold_interpreter_shutdown():
    script='''import socket,threading,urllib.request
import mdbm as m
entered=threading.Event()
def resolver(*args,**kwargs):
    entered.set()
    threading.Event().wait(60)
    return []
socket.getaddrinfo=resolver
urllib.request.getproxies=lambda:{}
client=m.GitHubClient(timeout=8)
worker=m.GitHubIOWorker()
assert worker.request('blocked-dns',lambda:client._request_json(
    'https://api.github.com/repos/example/project',512),lambda *args:None)
assert entered.wait(3)
client.close(); worker.close()
assert worker.thread.daemon and worker.thread.is_alive()
print('closed with resolver pending',flush=True)
'''
    result=subprocess.run([sys.executable,'-c',script],cwd=Path(m.__file__).parent,
                          capture_output=True,text=True,timeout=10)
    assert result.returncode==0,(result.stdout,result.stderr)
    assert result.stdout.strip()=='closed with resolver pending'

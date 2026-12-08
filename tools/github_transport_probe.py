"""Opt-in loopback HTTP/TLS and cache-ownership qualification; no GitHub traffic.

The source is copied to a private temporary directory before import. Certificates
and private keys are generated there and removed on exit, never written to the
report or repository. See docs/GITHUB_TRANSPORT_PROBE.md.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import gc
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from unittest import mock


API = 'https://api.github.com/repos/example/project'


def check(condition, detail):
    if not condition:
        raise AssertionError(detail)


def request_thread(function):
    done = threading.Event()
    result = []
    def run():
        try:
            result.append(function())
        except Exception as error:
            result.append(error)
        finally:
            done.set()
    thread = threading.Thread(target=run, name='probe-request', daemon=True)
    thread.start()
    return thread, done, result


def settle_threads():
    deadline = time.monotonic() + 1
    while threading.active_count() > 1 and time.monotonic() < deadline:
        time.sleep(.01)
    check(threading.active_count() == 1, 'Request or timer thread survived teardown')


def measurements():
    current, peak = tracemalloc.get_traced_memory() if tracemalloc.is_tracing() else (None, None)
    result = {'threads': threading.active_count(), 'python_bytes': current,
              'python_peak_bytes': peak, 'fds': None, 'rss_kib': None}
    if Path('/proc/self/fd').is_dir():
        result['fds'] = len(os.listdir('/proc/self/fd'))
    if Path('/proc/self/status').is_file():
        line = next(line for line in Path('/proc/self/status').read_text().splitlines()
                    if line.startswith('VmRSS:'))
        result['rss_kib'] = int(line.split()[1])
    return result


class LoopbackPeer:
    """Actual TCP and HTTP; optional actual TLS or a clearly marked TLS stand-in."""
    def __init__(self, module, mode, *, server_context=None, client_context=None,
                 proxy=False, disable_shutdown=False):
        self.m = module
        self.mode = mode
        self.server_context = server_context
        self.client_context = client_context
        self.proxy = proxy
        self.disable_shutdown = disable_shutdown
        self.stop = threading.Event()
        self.body_ready = threading.Event()
        self.requests = []
        self.errors = []
        self.listener = socket.socket()
        self.listener.bind(('127.0.0.1', 0))
        self.listener.listen(1)
        self.listener.settimeout(3)
        self.address = self.listener.getsockname()
        self.patches = contextlib.ExitStack()
        self.thread = threading.Thread(target=self.serve, name='probe-peer', daemon=True)

    def headers(self, stream):
        request = bytearray()
        while b'\r\n\r\n' not in request:
            chunk = stream.recv(4096)
            if not chunk:
                return False
            request.extend(chunk)
            check(len(request) <= 131072, 'Unexpectedly large local HTTP request')
        self.requests.append(bytes(request))
        return True

    def respond(self, stream):
        if self.mode in ('success', 'proxy', 'wrong-host', 'untrusted'):
            body = json.dumps({'type': 'file', 'encoding': 'base64',
                               'content': base64.b64encode(b'# Network').decode('ascii'),
                               'size': 9}).encode()
            stream.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: ' +
                           str(len(body)).encode() + b'\r\n\r\n' + body)
        elif self.mode == 'close-body':
            stream.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{')
            self.body_ready.set()
            self.stop.wait(3)
        elif self.mode == 'deadline-headers':
            stream.sendall(b'HTTP/1.1 200 OK\r\nX-Trickle: ')
            while not self.stop.wait(.01):
                stream.sendall(b'x')
        elif self.mode == 'http-error':
            stream.sendall(b'HTTP/1.1 403 Forbidden\r\nContent-Length: 100\r\n\r\nrefused')
        elif self.mode == 'redirect':
            stream.sendall(b'HTTP/1.1 302 Found\r\nLocation: https://other.invalid/private\r\n'
                           b'Content-Length: 100\r\n\r\nredirect')
        else:
            raise AssertionError('Unknown probe mode')

    def serve(self):
        try:
            raw, _ = self.listener.accept()
            with raw:
                raw.settimeout(3)
                if self.proxy:
                    if not self.headers(raw):
                        return
                    raw.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
                if self.server_context is None:
                    if self.headers(raw):
                        self.respond(raw)
                else:
                    with self.server_context.wrap_socket(raw, server_side=True) as stream:
                        if self.headers(stream):
                            self.respond(stream)
        except OSError as error:
            self.errors.append(type(error).__name__)
        except Exception as error:
            self.errors.append('unexpected: ' + repr(error))

    def __enter__(self):
        def lookup(host, port, *args, **kwargs):
            check((host, port) == (('proxy.invalid', 8080) if self.proxy else ('api.github.com', 443)),
                  'Unexpected DNS authority')
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', self.address)]
        self.patches.enter_context(mock.patch.object(socket, 'getaddrinfo', lookup))
        self.patches.enter_context(mock.patch.object(self.m.urllib.request, 'getproxies', lambda:
            {'https': 'http://probe-user:probe-password@proxy.invalid:8080'} if self.proxy else {}))
        if self.disable_shutdown:
            self.patches.enter_context(mock.patch.object(self.m._GitHubRequestGuard, '_shutdown',
                                                        staticmethod(lambda stream: None)))
        if self.client_context is not None:
            self.patches.enter_context(mock.patch.object(ssl, '_create_default_https_context',
                                                        lambda **kwargs: self.client_context))
        else:
            class PlainTLS(socket.socket):
                def do_handshake(self):
                    pass
            def wrap(context, stream, *, server_hostname=None, **kwargs):
                check(context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED,
                      'Default certificate verification was disabled')
                check(server_hostname == 'api.github.com', 'TLS used the wrong hostname')
                check(kwargs.get('do_handshake_on_connect') is False,
                      'TLS handshake was not registered before blocking')
                timeout = stream.gettimeout()
                result = PlainTLS(fileno=stream.detach())
                result.settimeout(timeout)
                return result
            self.patches.enter_context(mock.patch.object(ssl.SSLContext, 'wrap_socket', wrap))
        self.thread.start()
        return self

    def __exit__(self, *unused):
        self.stop.set()
        with contextlib.suppress(OSError):
            self.listener.shutdown(socket.SHUT_RDWR)
        self.listener.close()
        self.thread.join(4)
        self.patches.close()
        check(not self.thread.is_alive(), 'Loopback peer survived teardown')
        check(not any(error.startswith('unexpected:') for error in self.errors), self.errors)


def cycle(module, mode, *, tls=None, disable_shutdown=False):
    client = module.GitHubClient(timeout=.2 if mode == 'deadline-headers' else 2)
    location = module.GitHubLocation('example', 'project', 'main', 'README.md', False)
    negative_tls = mode in ('wrong-host', 'untrusted')
    if not negative_tls:
        client.cache.put(module.github_cache_key('document', location, location.path), '# Cached')
    peer = LoopbackPeer(module, mode, proxy=mode == 'proxy', disable_shutdown=disable_shutdown,
                        server_context=tls[0] if tls else None, client_context=tls[1] if tls else None)
    cancellation_seconds = None
    with peer:
        thread, done, result = request_thread(lambda: client.document(location, refresh=True))
        try:
            if mode == 'close-body':
                check(peer.body_ready.wait(2), 'Body did not start')
                started = time.monotonic()
                client.close()
                check(done.wait(1), 'Close left the reader blocked')
                cancellation_seconds = time.monotonic() - started
            else:
                check(done.wait(3), 'Request did not finish within its probe bound')
            if mode == 'close-body':
                check(isinstance(result[0], module.GitHubError) and 'closed' in str(result[0]),
                      ('Wrong cancellation result', result))
            elif negative_tls:
                check(isinstance(result[0], module.GitHubError), ('TLS validation accepted a bad peer', result))
            else:
                expected = ('# Network', 'network') if mode in ('success', 'proxy') else ('# Cached', 'stale cache')
                check(result == [expected], (mode, result))
            check(not client._requests, 'Request guard remained registered')
        finally:
            client.close()
            peer.stop.set()
            thread.join(3)
        check(not thread.is_alive(), 'Request thread survived teardown')
    if negative_tls:
        check(not peer.requests and peer.errors, 'Invalid TLS peer reached HTTP')
    else:
        check(len(peer.requests) == (2 if mode == 'proxy' else 1), 'Unexpected request or redirect count')
        origin = peer.requests[-1].lower()
        check(b'authorization:' not in origin and b'cookie:' not in origin,
              'Credentials leaked to the API origin')
        if mode == 'proxy':
            check(peer.requests[0].startswith(b'CONNECT api.github.com:443 '), 'Wrong proxy CONNECT authority')
            check(b'proxy-authorization: basic ' in peer.requests[0].lower(), 'Proxy credential was not exercised')
    return cancellation_seconds


def network_probe(module, cycles):
    modes = ('success', 'close-body', 'deadline-headers', 'http-error', 'redirect', 'proxy')
    for index in range(12):
        cycle(module, modes[index % len(modes)], disable_shutdown=index % 2 == 1)
    settle_threads()
    gc.collect()
    tracemalloc.start()
    baseline = measurements()
    checkpoints = []
    close_times = []
    counts = {mode: 0 for mode in modes}
    started = time.monotonic()
    for index in range(cycles):
        mode = modes[index % len(modes)]
        elapsed = cycle(module, mode, disable_shutdown=index % 2 == 1)
        counts[mode] += 1
        if elapsed is not None:
            close_times.append(elapsed)
        if (index + 1) % 100 == 0 or index + 1 == cycles:
            settle_threads()
            gc.collect()
            sample = measurements()
            check(sample['fds'] == baseline['fds'], 'File descriptors accumulated')
            checkpoints.append({'cycles': index + 1, **sample})
            print(json.dumps({'network_progress': checkpoints[-1]}), flush=True)
    final = measurements()
    check(final['python_bytes'] - baseline['python_bytes'] < 512 * 1024,
          'Retained Python allocations exceeded the probe allowance')
    tracemalloc.stop()
    return {'cycles': cycles, 'counts': counts, 'tls': 'stand-in; default verified context and hostname asserted',
            'shutdown_wakeup_disabled_cycles': cycles // 2,
            'seconds': time.monotonic() - started, 'baseline': baseline, 'final': final,
            'checkpoints': checkpoints, 'maximum_close_seconds': max(close_times, default=0)}


def cache_probe(module, root, writes):
    primary = module.StateStore(root / 'cache')
    follower_store = module.StateStore(root / 'cache')
    cache = module.GitHubCache(primary)
    follower = module.GitHubCache(follower_store)
    def snapshot():
        return {path.name: path.read_bytes() for path in primary.directory.iterdir()
                if module._GITHUB_CACHE_NAME.fullmatch(path.name)}
    try:
        check(primary.owns_lock and not follower_store.owns_lock, 'State ownership was not exclusive')
        for index in range(writes):
            cache.put('document-' + str(index), '# cached ' + str(index) + '\n' + ('文' * 100))
            check(len(cache.memory) <= module.GITHUB_CACHE_ENTRIES, 'Memory entry limit exceeded')
            check(cache.memory_bytes == sum(cache.memory_sizes.values()) <= module.GITHUB_CACHE_MEMORY_BYTES,
                  'Cache byte accounting diverged')
        before = snapshot()
        for index in range(200):
            follower.put('follower-' + str(index), 'must not publish')
        check(snapshot() == before, 'Follower wrote or evicted primary cache content')
        check(len(before) == min(writes, module.GITHUB_CACHE_ENTRIES), 'Disk entry budget was not enforced')
        cache.close()
        cache.put('late', 'must not publish')
        check(snapshot() == before, 'Closed cache published data')
        return {'primary_writes': writes, 'secondary_attempts': 200, 'entries': len(before),
                'disk_bytes': sum(map(len, before.values())), 'memory_bytes': cache.memory_bytes,
                'secondary_changed_disk': False, 'post_close_changed_disk': False}
    finally:
        cache.close()
        follower.close()
        follower_store.close()
        primary.close()


def tls_probe(module, root, repetitions, openssl):
    for name, hostname in (('good', 'api.github.com'), ('wrong', 'other.invalid')):
        subprocess.run([openssl, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                        '-keyout', str(root / (name + '.key')), '-out', str(root / (name + '.crt')),
                        '-days', '1', '-subj', '/CN=' + hostname, '-addext',
                        'subjectAltName=DNS:' + hostname], check=True, timeout=30,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    counts = {}
    started = time.monotonic()
    for mode in ('success', 'close-body', 'deadline-headers', 'wrong-host', 'untrusted'):
        name = 'wrong' if mode == 'wrong-host' else 'good'
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(root / (name + '.crt'), root / (name + '.key'))
        client = ssl.create_default_context()
        if mode != 'untrusted':
            client.load_verify_locations(cafile=root / (name + '.crt'))
        check(client.check_hostname and client.verify_mode == ssl.CERT_REQUIRED, 'TLS checks were weakened')
        count = 1 if mode in ('wrong-host', 'untrusted') else repetitions
        for _ in range(count):
            cycle(module, mode, tls=(server, client), disable_shutdown=True)
        counts[mode] = count
        print(json.dumps({'real_tls_progress': {mode: count}}), flush=True)
    settle_threads()
    return {'cycles': sum(counts.values()), 'counts': counts, 'tls': ssl.OPENSSL_VERSION,
            'shutdown_wakeup_disabled': True, 'seconds': time.monotonic() - started,
            'wrong_hostname_rejected_before_http': True, 'untrusted_certificate_rejected_before_http': True,
            'certificates_and_private_keys': 'ephemeral; removed at probe exit', 'final': measurements()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1] / 'mdbm.py')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cycles', type=int, default=600)
    parser.add_argument('--cache-writes', type=int, default=600)
    parser.add_argument('--tls-repetitions', type=int, default=10)
    parser.add_argument('--openssl', default=shutil.which('openssl'))
    args = parser.parse_args()
    if not 1 <= args.cycles <= 10000 or not 1 <= args.cache_writes <= 10000:
        parser.error('cycles and cache-writes must be between 1 and 10000')
    if not 1 <= args.tls_repetitions <= 1000 or not args.openssl:
        parser.error('TLS repetitions must be between 1 and 1000; OpenSSL executable is required')
    if args.output.exists():
        parser.error('output already exists; choose a new report filename')
    source = args.source.resolve().read_bytes()
    if len(source) > 8 * 1024 * 1024:
        parser.error('source exceeds the probe budget')
    report = {'schema': 'mdbm-github-transport-probe/1.0',
              'source_sha256': hashlib.sha256(source).hexdigest(),
              'probe_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'python': sys.version.split()[0], 'platform': platform.platform(),
              'scope': 'Loopback only; real TCP/HTTP and separate real TLS; no GitHub service requests',
              'passed': False}
    try:
        report['source_git_revision'] = subprocess.check_output(
            ['git', '-C', str(args.source.resolve().parent), 'rev-parse', 'HEAD'], text=True).strip()
        head_source = subprocess.check_output(
            ['git', '-C', str(args.source.resolve().parent), 'show', 'HEAD:./' + args.source.name])
        report['source_matches_git_head'] = hashlib.sha256(head_source).hexdigest() == report['source_sha256']
    except (OSError, subprocess.SubprocessError):
        report['source_git_revision'] = None
        report['source_matches_git_head'] = None
    started = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix='mdbm-github-probe-') as directory:
            root = Path(directory)
            frozen = root / 'mdbm-frozen.py'
            frozen.write_bytes(source)
            spec = importlib.util.spec_from_file_location('_mdbm_github_probe', frozen)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            report['network'] = network_probe(module, args.cycles)
            report['cache'] = cache_probe(module, root, args.cache_writes)
            report['real_tls'] = tls_probe(module, root, args.tls_repetitions, args.openssl)
            report['passed'] = True
    except Exception as error:
        report['failure'] = type(error).__name__ + ': ' + str(error)
        raise
    finally:
        report['total_seconds'] = time.monotonic() - started
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(json.dumps({'passed': report['passed'], 'output': str(args.output)}), flush=True)


if __name__ == '__main__':
    main()

"""Opt-in sustained persistence qualification; never collected by pytest.

The probe freezes one mdbm.py, uses real private files and a real bounded disk
worker, and compares them with an independent string/save oracle. It does not
measure terminal latency or perform network requests. See PERSISTENCE_PROBE.md.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys
import tempfile
import time
import tracemalloc
from typing import Any


MAX_LOG_BYTES = 32 * 1024 * 1024


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def source_bytes(text: str, newline: str, bom: bool) -> bytes:
    return (b'\xef\xbb\xbf' if bom else b'') + text.replace('\n', newline).encode('utf-8')


@dataclasses.dataclass
class ExpectedDocument:
    identity: str
    path: Path
    text: str
    saved: str
    newline: str
    bom: bool


class Probe:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        args.output.mkdir(parents=True, exist_ok=False)
        self.log = (args.output / 'progress.jsonl').open('x', encoding='utf-8')
        self.log_bytes = 0
        source = args.source.read_bytes()
        if len(source) > 8 * 1024 * 1024:
            raise ValueError('MDBM source exceeds the probe source-copy budget')
        frozen = args.output / 'mdbm-frozen.py'
        frozen.write_bytes(source)
        frozen.chmod(0o444)
        self.source_sha = digest(source)
        try:
            revision = subprocess.check_output(
                ['git', '-C', str(args.source.parent), 'rev-parse', 'HEAD'],
                stderr=subprocess.DEVNULL, timeout=5).decode().strip()
            head_source = subprocess.check_output(
                ['git', '-C', str(args.source.parent), 'show', 'HEAD:./' + args.source.name],
                stderr=subprocess.DEVNULL, timeout=5)
            source_matches_head = digest(head_source) == self.source_sha
        except (OSError, subprocess.SubprocessError):
            revision = None; source_matches_head = None
        spec = importlib.util.spec_from_file_location('_mdbm_persistence_probe', frozen)
        if spec is None or spec.loader is None:
            raise RuntimeError('Cannot load frozen MDBM source')
        self.m = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.m
        spec.loader.exec_module(self.m)
        self.root = Path(tempfile.mkdtemp(prefix='mdbm-persistence-', dir=args.temp_dir))
        self.workspace = None
        self.worker = None
        self.restored = None
        self.expected: dict[str, ExpectedDocument] = {}
        self.retained: dict[str, dict[str, Any]] = {}
        self.failures: list[dict[str, Any]] = []
        self.failure_count = 0
        self.counts = {'edits': 0, 'save_requests': 0, 'saves_completed': 0,
                       'recovery_publications': 0, 'session_publications': 0,
                       'cancelled_inventory_reads': 0, 'checkpoints': 0}
        self.queue_peak = 0
        self.cache_peak = 0
        self.cache_bytes_peak = 0
        self.workspace_bytes_peak = 0
        self.workspace_files_peak = 0
        self.started = time.monotonic()
        self.rng = random.Random(args.seed)
        self.restoration_verified = False
        self.clean_teardown = False
        self.metadata = {
            'schema': 'mdbm-persistence-probe/1.0', 'source_sha256': self.source_sha,
            'source_git_revision': revision, 'source_matches_git_head': source_matches_head,
            'source_path': str(args.source),
            'frozen_source': str(frozen), 'python': sys.version.split()[0],
            'platform': platform.platform(), 'started_utc': datetime.datetime.now(
                datetime.timezone.utc).isoformat(), 'workspace': str(self.root),
            'settings': {key: getattr(args, key) for key in (
                'duration', 'edit_hz', 'progress_seconds', 'documents',
                'document_bytes', 'retained_archives', 'queue_capacity', 'seed')},
            'scope': 'Real files and worker; independent text/save/recovery oracle; '
                     'no terminal, preview worker, network or physical power-loss simulation.'}
        (args.output / 'run.json').write_text(json.dumps(self.metadata, indent=2) + '\n', encoding='utf-8')

    def emit(self, event: str, **fields: Any) -> None:
        record = {'event': event, 'elapsed_seconds': round(time.monotonic() - self.started, 3),
                  'source_sha256': self.source_sha, **fields}
        line = json.dumps(record, ensure_ascii=True, separators=(',', ':')) + '\n'
        if self.log_bytes + len(line.encode()) > MAX_LOG_BYTES:
            raise RuntimeError('Probe progress log reached its 32 MiB budget')
        self.log.write(line); self.log.flush(); self.log_bytes += len(line.encode())
        print(line, end='', flush=True)

    def fail(self, stage: str, error: BaseException | str, **context: Any) -> None:
        self.failure_count += 1
        detail = {'stage': stage, 'error': str(error)[:8192], **context}
        if len(self.failures) < 128:
            self.failures.append(detail)
        self.emit('failure', **detail)

    @staticmethod
    def require(condition: bool, message: str) -> None:
        if not condition:
            raise AssertionError(message)

    @staticmethod
    def archive_identity(path: Path) -> dict[str, Any]:
        info = path.stat()
        return {'device': info.st_dev, 'inode': info.st_ino, 'size': info.st_size,
                'mtime_ns': info.st_mtime_ns, 'sha256': digest(path.read_bytes())}

    def setup(self) -> None:
        m = self.m
        raw = {'schema': 'mdbm-config/1.0',
               'application': {'root': str(self.root), 'state_directory': str(self.root / '.mdbm')},
               'appearance': {'theme': 'minimal', 'motion': 'off', 'theme_directories': []}}
        self.config = m.load_config(self.root / 'mdbm.conf', raw=raw)
        initial = []
        for index in range(self.args.documents):
            line = f'document {index:02d}: independent source oracle\n'
            # ASCII starts at exactly the requested normalized UTF-8 byte size.
            # Physical source bytes also include each newline/BOM policy.
            text = (line * (self.args.document_bytes // len(line) + 1))[:self.args.document_bytes]
            newline = '\r\n' if index % 2 else '\n'
            bom = index % 3 == 1
            path = self.root / f'document-{index:02d}.md'
            path.write_bytes(source_bytes(text, newline, bom))
            initial.append((path, text, newline, bom))
        w = self.workspace = m.Workspace(self.config, initial[0][0], restore=False)
        for path, _, _, _ in initial[1:]:
            w.open_path(path)
        for path, text, newline, bom in initial:
            state = w._state_by_path(path)
            self.require(state is not None, 'Initial source did not open')
            self.expected[state.id] = ExpectedDocument(state.id, path, text, text, newline, bom)
        for index in range(self.args.retained_archives):
            name = f'recovery-{index + 1:032x}.json'
            text = (f'archive {index} \\ é 🦊\n' * 1800)[:32768]
            item = {'document_id': f'{index + 1000:032x}', 'path': None, 'text': text,
                    'digest': digest(text.encode()), 'baseline': digest(b''),
                    'fingerprint': None, 'cursor': 0, 'anchor': None, 'newline': '\n', 'bom': False}
            record = {'schema': 'mdbm-recovery/2.0', 'root': str(self.root),
                      'active_document': item['document_id'], 'documents': [item], 'timestamp': index}
            path = w.store.directory / name
            if index % 3 == 0:
                w.store.write(name, record)
            elif index % 3 == 1:
                path.write_text(json.dumps(record, ensure_ascii=True), encoding='utf-8')
            else:
                path.write_text(json.dumps({**item, 'schema': 'mdbm-recovery/1.0',
                                           'root': str(self.root), 'timestamp': index},
                                          ensure_ascii=True), encoding='utf-8')
            self.retained[name] = self.archive_identity(path)
        self.worker = w.io_worker = m.SerialIOWorker(capacity=self.args.queue_capacity)
        original_submit = w.submit_io

        def submit(key, work, complete, *, replace_pending=False):
            saved = None
            if key.startswith('save:'):
                expected = self.expected[key.removeprefix('save:')]
                saved = expected, expected.text

            def run():
                value = work()
                if key == 'recovery' or key.startswith('recovery-transaction-'):
                    self.counts['recovery_publications'] += 1
                elif key == 'session':
                    self.counts['session_publications'] += 1
                return value

            def done(value, error):
                if error is not None and not isinstance(error, m.CancelledWork):
                    self.fail('worker', error, key=key)
                if saved is not None:
                    expected, text = saved
                    if error is None and not isinstance(value, m.SaveConflict):
                        try:
                            raw = source_bytes(text, expected.newline, expected.bom)
                            self.require(expected.path.read_bytes() == raw,
                                         'Completed Save differs from its captured independent source')
                            expected.saved = text
                            self.counts['saves_completed'] += 1
                        except Exception as exc:
                            self.fail('save-oracle', exc, path=expected.path.name)
                    elif error is None:
                        self.fail('unexpected-save-conflict', value.message, path=expected.path.name)
                complete(value, error)

            accepted = original_submit(key, run, done, replace_pending=replace_pending)
            self.measure_queue()
            return accepted

        w.submit_io = submit
        self.checkpoint()
        self.started = time.monotonic()
        tracemalloc.start()
        self.emit('started', settings=self.metadata['settings'], retained_archives=self.retained)

    def measure_queue(self) -> None:
        worker = self.worker
        if worker is None:
            return
        with worker.condition:
            outstanding = len(worker.pending) + len(worker.results) + int(worker.running is not None)
        self.queue_peak = max(self.queue_peak, outstanding)
        self.require(outstanding <= self.args.queue_capacity, 'Disk worker exceeded accepted-work capacity')

    def settle(self, timeout: float = 20) -> None:
        w, worker = self.workspace, self.worker
        if w is None or worker is None:
            return
        deadline = time.monotonic() + timeout
        while worker.busy():
            w._cancel_obsolete_recovery_reads()
            w._poll_io()
            self.measure_queue()
            self.require(time.monotonic() < deadline, 'Accepted disk work failed to settle within 20 seconds')
            with worker.condition:
                if not worker.results and (worker.running or worker.pending):
                    worker.condition.wait(timeout=.02)
        self.require(not w._pending_saves, 'Save registration survived a drained disk queue')
        self.require(not w._recovery_reads, 'Cancelled inventory registration survived a drained queue')

    def verify_documents(self, w) -> None:
        self.require(len(w.documents) == len(self.expected), 'Open document count changed unexpectedly')
        for expected in self.expected.values():
            state = w._state_by_path(expected.path)
            self.require(state is not None, 'Expected document disappeared')
            doc = state.doc
            self.require(doc.text == expected.text, f'Text oracle mismatch: {expected.path.name}')
            self.require(doc._baseline == digest(expected.saved.encode()),
                         f'Saved baseline oracle mismatch: {expected.path.name}')
            self.require(doc.dirty == (expected.text != expected.saved),
                         f'Dirty-state oracle mismatch: {expected.path.name}')
            self.require(doc.newline == expected.newline and doc.bom == expected.bom,
                         f'Source format changed: {expected.path.name}')
            self.require(expected.path.read_bytes() == source_bytes(expected.saved, expected.newline, expected.bom),
                         f'Source byte oracle mismatch: {expected.path.name}')
            self.require(len(doc.undo_stack) <= self.m.MAX_UNDO_STEPS and doc.undo_bytes <= self.m.MAX_UNDO_BYTES,
                         'Undo history exceeded its advertised bounds')

    def verify_recovery(self, w) -> None:
        dirty = {item.identity: item for item in self.expected.values() if item.text != item.saved}
        if not dirty:
            self.require(not (w.store.directory / w.store.recovery_name).exists(),
                         'A clean document set retained an active recovery snapshot')
            return
        record = w.store.read_recovery(w.store.recovery_name, w.files.max_bytes)
        docs = record['documents']
        self.require({item['document_id'] for item in docs} == set(dirty), 'Recovery document set differs from oracle')
        for item in docs:
            expected = dirty[item['document_id']]
            self.require(item['text'] == expected.text, 'Recovery source differs from oracle')
            self.require(item['digest'] == digest(expected.text.encode()), 'Recovery digest differs from oracle')
            self.require(item['baseline'] == digest(expected.saved.encode()), 'Recovery baseline differs from oracle')
            raw = source_bytes(expected.saved, expected.newline, expected.bom)
            self.require(item['fingerprint']['sha256'] == digest(raw) and item['fingerprint']['size'] == len(raw),
                         'Recovery fingerprint differs from independently encoded source bytes')

    def verify_retained(self, store) -> None:
        for name, identity in self.retained.items():
            self.require(self.archive_identity(store.directory / name) == identity,
                         f'Retained archive changed: {name}')

    def checkpoint(self) -> None:
        w = self.workspace
        self.settle()
        w.persist_recovery(); w.persist_session()
        self.settle()
        self.verify_documents(w); self.verify_recovery(w); self.verify_retained(w.store)
        session = w.store.read('session.json')
        self.require({item['id'] for item in session['documents']} == set(self.expected),
                     'Session identities differ from the open-document oracle')
        self.require(session['active_document'] == w.active_document_id, 'Session active document is stale')
        self.counts['checkpoints'] += 1

    def resource_record(self) -> dict[str, Any]:
        store = self.workspace.store
        self.cache_peak = max(self.cache_peak, len(store._metadata_cache))
        self.cache_bytes_peak = max(self.cache_bytes_peak, store._metadata_cache_bytes)
        self.require(len(store._metadata_cache) <= self.m.RECOVERY_METADATA_CACHE_ENTRIES,
                     'Recovery metadata cache exceeded its entry limit')
        self.require(store._metadata_cache_bytes <= self.m.RECOVERY_METADATA_CACHE_BYTES,
                     'Recovery metadata cache exceeded its byte limit')
        files = [p for p in self.root.rglob('*') if p.is_file()]
        workspace_bytes = sum(p.stat().st_size for p in files)
        self.workspace_bytes_peak = max(self.workspace_bytes_peak, workspace_bytes)
        self.workspace_files_peak = max(self.workspace_files_peak, len(files))
        current, peak = tracemalloc.get_traced_memory()
        rss = None
        try:
            rss = int(Path('/proc/self/statm').read_text().split()[1]) * os.sysconf('SC_PAGE_SIZE')
        except (OSError, ValueError, AttributeError):
            pass
        return {'queue_peak': self.queue_peak, 'queue_capacity': self.args.queue_capacity,
                'cache_entries': len(store._metadata_cache), 'cache_bytes': store._metadata_cache_bytes,
                'cache_entries_peak': self.cache_peak, 'cache_bytes_peak': self.cache_bytes_peak,
                'traced_python_bytes': current, 'traced_python_peak_bytes': peak, 'rss_bytes': rss,
                'workspace_bytes': workspace_bytes, 'workspace_bytes_peak': self.workspace_bytes_peak,
                'workspace_files': len(files), 'workspace_files_peak': self.workspace_files_peak,
                'undo_steps': {item.path.name: len(self.workspace._state_by_path(item.path).doc.undo_stack)
                               for item in self.expected.values()},
                'source_sha256': {item.path.name: digest(source_bytes(item.saved, item.newline, item.bom))
                                  for item in self.expected.values()}}

    def edit(self) -> None:
        expected = self.rng.choice(tuple(self.expected.values()))
        w = self.workspace
        w.activate_document(expected.identity)
        start = self.rng.randrange(max(1, len(expected.text) - 8))
        replacement = self.rng.choice(('alpha\nβ!', '🦊 line!\n', 'é text  ', '\\value\n!'))
        end = min(len(expected.text), start + len(replacement))
        wanted = expected.text[:start] + replacement + expected.text[end:]
        w.doc.replace_range(start, end, replacement)
        expected.text = wanted
        self.require(w.doc.text == wanted, 'Edit result differs from independent splice oracle')
        self.counts['edits'] += 1

    def exercise(self) -> None:
        self.setup()
        next_edit = next_recovery = next_session = next_save = next_inventory = time.monotonic()
        period = max(self.args.progress_seconds, self.args.duration / 4096)
        next_progress = time.monotonic() + period
        end = time.monotonic() + self.args.duration
        save_index = 0
        while time.monotonic() < end and not self.failure_count:
            now = time.monotonic()
            self.workspace._poll_io(); self.measure_queue()
            if now >= next_edit:
                self.edit(); next_edit = now + 1 / self.args.edit_hz
                # Small bursts exercise pending-state replacement, without an
                # unbounded producer when the worker is temporarily slower.
                if self.counts['edits'] % 100 < 10:
                    self.workspace.persist_recovery()
            if now >= next_recovery:
                self.workspace.persist_recovery(); next_recovery = now + 1
            if now >= next_session:
                self.workspace.persist_session(); next_session = now + 1.5
            if now >= next_save:
                expected = tuple(self.expected.values())[save_index % len(self.expected)]
                self.workspace.activate_document(expected.identity)
                self.workspace.save(); self.counts['save_requests'] += 1
                save_index += 1; next_save = now + 2
            if now >= next_inventory:
                self.workspace.show_recovery_inventory(); self.workspace.escape()
                self.counts['cancelled_inventory_reads'] += 1
                next_inventory = now + 3
            if now >= next_progress:
                self.checkpoint()
                self.emit('progress', counts=dict(self.counts), resources=self.resource_record())
                next_progress = time.monotonic() + period
            time.sleep(min(.01, max(0, next_edit - time.monotonic())))
        self.edit()  # Ensure final recovery/Restore is exercised, even after a just-completed Save.
        self.checkpoint()
        self.emit('workload-finished', counts=dict(self.counts), resources=self.resource_record())
        if not self.failure_count:
            self.verify_restart()

    def verify_restart(self) -> None:
        w = self.workspace
        self.worker.close(); w.io_worker = None
        self.require(not self.worker.thread.is_alive(), 'Disk worker survived its close')
        self.require(not self.worker.busy(), 'Completions remained after the final checkpoint')
        w._shutting_down = True; w._finish_persistence(); w.github.close()
        self.require(w._shutdown_error is None, 'Final persistence failed before restart')
        self.require(not w.store.enabled and not w.store.owns_lock, 'Old store retained ownership')
        restored = self.restored = self.m.Workspace(self.config, restore=True)
        self.require(restored.store.owns_lock, 'Restart did not acquire released primary ownership')
        self.require(bool(restored.overlays) and restored.overlays[-1].title == 'Unsaved recovery found',
                     'Restart did not offer its latest recovery snapshot')
        restored.overlay_action({'row': 0})
        self.verify_documents(restored); self.verify_recovery(restored); self.verify_retained(restored.store)
        self.restoration_verified = True
        restored.request_quit()
        for _ in range(self.args.documents + 1):
            if restored.clean_exit:
                break
            self.require(bool(restored.overlays) and restored.overlays[-1].title == 'Unsaved changes',
                         'Clean teardown did not present the expected dirty-document guard')
            restored.overlay_action({'row': 1})  # Explicit Discard of this probe's temporary current work.
        self.require(restored.clean_exit, 'Clean teardown failed to finish guarded Discard')
        self.require(not (restored.store.directory / restored.store.recovery_name).exists(),
                     'Clean teardown left current recovery after explicit Discard')
        self.verify_retained(restored.store)
        restored._shutting_down = True; restored._finish_persistence(); restored.github.close()
        self.require(restored._shutdown_error is None, 'Clean teardown persistence failed')
        self.require(not list(restored.store.directory.glob('lease-*.json'))
                     and not (restored.store.directory / 'lock.json').exists(),
                     'Clean teardown left owner or follower leases')
        self.clean_teardown = True
        self.emit('restoration-verified', clean_teardown=True, retained_archive_count=len(self.retained))

    def finish(self) -> int:
        for w in (self.restored, self.workspace):
            if w is None:
                continue
            try:
                if w.io_worker is not None:
                    w._shutting_down = True; w._cancel_obsolete_recovery_reads()
                    worker = w.io_worker; worker.close(); w.io_worker = None
                    while worker.busy(): w._poll_io(worker)
                w.github.close()
                if w.store is not None: w.store.close()
            except Exception as exc:
                self.fail('teardown', exc)
        summary = {**self.metadata, 'elapsed_seconds': round(time.monotonic() - self.started, 3),
                   'passed': self.failure_count == 0 and self.restoration_verified and self.clean_teardown,
                   'counts': self.counts, 'failure_count': self.failure_count, 'failures': self.failures,
                   'restoration_verified': self.restoration_verified, 'clean_teardown': self.clean_teardown,
                   'queue_peak': self.queue_peak, 'cache_entries_peak': self.cache_peak,
                   'cache_bytes_peak': self.cache_bytes_peak, 'workspace_bytes_peak': self.workspace_bytes_peak,
                   'workspace_files_peak': self.workspace_files_peak,
                   'traced_python_peak_bytes': tracemalloc.get_traced_memory()[1],
                   'retained_archives': self.retained,
                   'workspace_retained': bool(self.failure_count and self.args.keep_on_failure)}
        (self.args.output / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
        self.emit('finished', passed=summary['passed'], failure_count=self.failure_count,
                  summary=str(self.args.output / 'summary.json'))
        self.log.close()
        if not summary['workspace_retained']:
            shutil.rmtree(self.root)
        return 0 if summary['passed'] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1] / 'mdbm.py')
    parser.add_argument('--output', type=Path, required=True, help='New output directory for frozen source and bounded JSON reports')
    parser.add_argument('--duration', type=float, default=30, help='Workload seconds, 1..86400 (default: 30)')
    parser.add_argument('--edit-hz', type=float, default=20, help='Maximum edit frequency, 1..100 (default: 20)')
    parser.add_argument('--progress-seconds', type=float, default=10, help='JSON/checkpoint interval, 1..300 (default: 10)')
    parser.add_argument('--documents', type=int, default=4)
    parser.add_argument('--document-bytes', type=int, default=128 * 1024, help='Initial normalized UTF-8 bytes per document, 1024..1048576')
    parser.add_argument('--retained-archives', type=int, default=6)
    parser.add_argument('--queue-capacity', type=int, default=8)
    parser.add_argument('--seed', type=int, default=7251)
    parser.add_argument('--temp-dir', type=Path, default=Path('/tmp') if Path('/tmp').is_dir() else None)
    parser.add_argument('--keep-on-failure', action='store_true', help='Keep only a failed temporary workspace for inspection')
    args = parser.parse_args()
    for name, low, high in (('duration', 1, 86400), ('edit_hz', 1, 100), ('progress_seconds', 1, 300),
                            ('documents', 1, 16), ('document_bytes', 1024, 1024 * 1024),
                            ('retained_archives', 1, 32), ('queue_capacity', 2, 72)):
        if not low <= getattr(args, name) <= high:
            parser.error(f'--{name.replace("_", "-")} must be between {low} and {high}')
    args.source = args.source.resolve(); args.output = args.output.absolute()
    probe = Probe(args)
    try:
        probe.exercise()
    except BaseException as exc:
        probe.fail('probe', exc)
    return probe.finish()


if __name__ == '__main__':
    raise SystemExit(main())

"""Bound all recovery metadata, including JSON syntax, without charging source."""
import io
import json

import pytest

import mdbm as m
from test_recovery_storage import bundle


@pytest.mark.parametrize('position',['leading','trailing','between_fields','between_documents'])
@pytest.mark.parametrize('metadata_only',[True,False])
def test_legacy_whitespace_cannot_evade_aggregate_metadata_budget(tmp_path,monkeypatch,position,metadata_only):
    store=m.StateStore(tmp_path/'state')
    try:
        record=bundle(tmp_path,['kept text','sibling text'])
        raw=json.dumps(record)
        padding=' \t\n\r'*300
        if position=='leading': raw=padding+raw
        elif position=='trailing': raw+=padding
        elif position=='between_fields': raw=raw.replace('"root":','"root"'+padding+':',1)
        else: raw=raw.replace('}, {','},'+padding+'{',1)
        path=store.directory/'recovery.json'; path.write_text(raw,encoding='utf-8')
        original=path.read_bytes()
        monkeypatch.setattr(m,'RECOVERY_MANIFEST_BYTES',1024)
        with pytest.raises(m.MDBMError,match='metadata exceeds its aggregate size limit'):
            if metadata_only: store.recovery_metadata('recovery.json',4096)
            else: store.read_recovery('recovery.json',4096)
        assert path.read_bytes()==original
        with m.StateFileLock(store.directory/'recovery.guard'):
            pass  # Invalid framing must still release the shared transaction.
    finally: store.close()


@pytest.mark.parametrize('metadata_only',[True,False])
@pytest.mark.parametrize('framing_newline',['\n','\r','\r\n'])
def test_exact_legacy_metadata_budget_includes_framing_but_excludes_inline_text(
        tmp_path,monkeypatch,metadata_only,framing_newline):
    store=m.StateStore(tmp_path/'state')
    try:
        texts=['\x00\\"é😀\n'*1000,'shared content'*1000]
        record=bundle(tmp_path,texts)
        raw=json.dumps(record,ensure_ascii=True,indent=2).replace('\n',framing_newline)
        # All bytes except the inline text JSON values are metadata: keys,
        # punctuation, indentation and enclosing document/envelope braces.
        metadata_bytes=len(raw.encode('utf-8'))-sum(len(json.dumps(text,ensure_ascii=True).encode('utf-8'))
                                                   for text in texts)
        path=store.directory/'recovery.json'; path.write_bytes(raw.encode('utf-8'))
        monkeypatch.setattr(m,'RECOVERY_MANIFEST_BYTES',metadata_bytes)
        if metadata_only:
            recovered=store.recovery_metadata('recovery.json',32768)
            assert [item['text'] for item in recovered['documents']]==[None,None]
        else:
            assert store.read_recovery('recovery.json',32768)==record
        monkeypatch.setattr(m,'RECOVERY_MANIFEST_BYTES',metadata_bytes-1)
        with pytest.raises(m.MDBMError,match='metadata exceeds its aggregate size limit'):
            if metadata_only: store.recovery_metadata('recovery.json',32768)
            else: store.read_recovery('recovery.json',32768)
    finally: store.close()


class CountingStream(io.StringIO):
    def __init__(self,value):
        super().__init__(value); self.reads=0; self.characters=0
    def read(self,size=-1):
        self.reads+=1
        value=super().read(size); self.characters+=len(value)
        return value


def test_oversized_padding_is_rejected_after_one_bounded_chunk(monkeypatch):
    stream=CountingStream(' '*(1024*1024)+'{}')
    monkeypatch.setattr(m,'RECOVERY_MANIFEST_BYTES',1024)
    with pytest.raises(m.MDBMError,match='metadata exceeds'):
        m.RecoveryJSONReader(stream,4096,True).read()
    assert stream.reads==1 and stream.characters==65536


@pytest.mark.parametrize('metadata_only',[True,False])
def test_large_legacy_text_scan_checks_cancellation_at_chunk_boundaries(tmp_path,metadata_only):
    raw=json.dumps(bundle(tmp_path,['text '*(512*1024)]))
    stream=CountingStream(raw)
    reader=m.RecoveryJSONReader(stream,4*1024*1024,metadata_only,
                                cancelled=lambda:stream.reads>=2)
    with pytest.raises(m.CancelledWork): reader.read()
    assert stream.reads==2 and stream.characters==2*65536


def test_cancelled_metadata_read_releases_guard_and_preserves_archive(tmp_path):
    store=m.StateStore(tmp_path/'state')
    try:
        path=store.directory/'recovery.json'
        raw=json.dumps(bundle(tmp_path,['legacy source '*20000])).encode()
        path.write_bytes(raw)
        calls=[]
        def cancelled():
            calls.append(True)
            return len(calls)>=3
        with pytest.raises(m.CancelledWork):
            store.recovery_metadata('recovery.json',1024*1024,cancelled=cancelled)
        assert path.read_bytes()==raw
        with m.StateFileLock(store.directory/'recovery.guard'):
            pass
        assert store.read_recovery('recovery.json',1024*1024)['documents'][0]['text']=='legacy source '*20000
    finally: store.close()


@pytest.mark.parametrize('character',['\u00a0','\v','\f'])
def test_non_json_whitespace_is_not_accepted_as_envelope_syntax(character):
    with pytest.raises(m.MDBMError,match='framing'):
        m.RecoveryJSONReader(io.StringIO(character+'{}'),4096,True).read()

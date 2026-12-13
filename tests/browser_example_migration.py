"""Bundled browser examples may be refreshed only when untouched."""
import base64
import copy
import hashlib

import pytest

from web import adapter


def setup_example(tmp_path, monkeypatch):
    old = b'# Old bundled example\n'
    new = b'# Current bundled example\n'
    examples = tmp_path/'examples'
    examples.mkdir()
    (examples/'tour.md').write_bytes(new)
    monkeypatch.setattr(adapter, 'APP', tmp_path)
    monkeypatch.setattr(adapter, 'EXAMPLE_PREVIOUS_SHA256',
                        {'tour.md': hashlib.sha256(old).hexdigest()})
    rec = dict(path='/workspace/tour.md', text=old.decode(), dirty=False,
               newline='\n', bom=False, github=None, cursor=4, id='original')
    data = dict(schema=1, files={'tour.md': base64.b64encode(old).decode(),
                               'personal.md': base64.b64encode(b'My work').decode()},
                documents=[rec], session={'active_document': 'original'})
    return old, new, data


def test_untouched_example_refreshes_file_and_open_tab(tmp_path, monkeypatch):
    _, new, data = setup_example(tmp_path, monkeypatch)
    personal = data['files']['personal.md']
    assert adapter.update_bundled_examples(data) == 1
    assert base64.b64decode(data['files']['tour.md']) == new
    assert data['documents'][0]['text'] == new.decode()
    assert data['documents'][0]['id'] == 'original'
    assert data['documents'][0]['cursor'] == 4
    assert data['files']['personal.md'] == personal
    assert adapter.update_bundled_examples(data) == 0


@pytest.mark.parametrize('change', ['dirty','different-text','changed-file','bom',
                                    'newline','remote','other-dirty-tab'])
def test_modified_example_is_preserved(tmp_path, monkeypatch, change):
    _, _, data = setup_example(tmp_path, monkeypatch)
    rec = data['documents'][0]
    if change == 'dirty': rec['dirty'] = True
    elif change == 'different-text': rec['text'] += 'edit'
    elif change == 'changed-file': data['files']['tour.md'] = base64.b64encode(b'Edited').decode()
    elif change == 'bom': rec['bom'] = True
    elif change == 'newline': rec['newline'] = '\r\n'
    elif change == 'remote': rec['github'] = {'path': 'tour.md'}
    else: data['documents'].append(dict(rec, dirty=True, id='other'))
    before = copy.deepcopy(data)
    assert adapter.update_bundled_examples(data) == 0
    assert data == before


def test_closed_untouched_example_refreshes_only_file(tmp_path, monkeypatch):
    _, new, data = setup_example(tmp_path, monkeypatch)
    data['documents'] = []
    assert adapter.update_bundled_examples(data) == 1
    assert base64.b64decode(data['files']['tour.md']) == new

"""Chosen workspace aliases canonicalize without admitting descendant links."""
import os
from pathlib import Path

import pytest

import mdbm as m


@pytest.fixture
def aliased_root(tmp_path):
    root=tmp_path/'real workspace'; root.mkdir()
    alias=tmp_path/'chosen alias'
    try: alias.symlink_to(root,target_is_directory=True)
    except OSError: pytest.skip('Directory symlinks unavailable')
    return root,alias,m.SafeFiles(alias)


def test_explicitly_chosen_alias_saves_and_loads_canonical_paths(aliased_root):
    root,alias,files=aliased_root
    target=alias/'note.md'
    fingerprint=files.save(target,'one',None)
    assert files.resolve(target)==root/'note.md'
    assert files.load(target).text=='one'
    assert files.load(target).path==root/'note.md'
    files.save(root/'note.md','two',fingerprint)
    assert target.read_text()=='two'
    with pytest.raises(m.ConflictError): files.save(target,'stale',fingerprint)
    assert files.resolve(alias,allow_root=True)==root


def test_chosen_alias_does_not_admit_siblings_or_other_aliases(tmp_path,aliased_root):
    root,alias,files=aliased_root
    foreign=tmp_path/'unselected alias'; foreign.symlink_to(root,target_is_directory=True)
    for path in (alias/'..'/'outside.md',tmp_path/'chosen alias sibling'/'note.md',foreign/'note.md'):
        with pytest.raises(m.PathError,match='escapes'): files.resolve(path)


def test_alias_preserves_custom_state_directory_protection(aliased_root):
    root,alias,files=aliased_root
    files.protected_paths=(alias/'private-state',)
    for path in (alias/'private-state'/'session.json',root/'private-state'/'session.json'):
        with pytest.raises(m.PathError,match='protected'): files.resolve(path)
        assert files.resolve(path,allow_state=True)==root/'private-state'/'session.json'
    with pytest.raises(m.PathError,match='protected'): files.resolve(alias/'.mdbm'/'recovery.json')


def test_alias_still_checks_every_descendant_link(tmp_path,aliased_root):
    root,alias,files=aliased_root
    outside=tmp_path/'outside'; outside.mkdir()
    inside=root/'inside'; inside.mkdir()
    for name,destination in (('external',outside),('internal',inside)):
        (root/name).symlink_to(destination,target_is_directory=True)
        for base in (root,alias):
            with pytest.raises(m.PathError,match='links and junctions'):
                files.resolve(base/name/'new.md')
    assert not list(inside.iterdir()) and not list(outside.iterdir())


@pytest.mark.skipif(os.name!='nt',reason='Windows 8.3 root spelling')
def test_native_windows_short_root_accepts_absolute_save_and_protects_state(tmp_path):
    import ctypes
    from ctypes import wintypes
    root=(tmp_path/'portable workspace long name'); root.mkdir()
    root=root.resolve()
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    short_name=kernel.GetShortPathNameW
    short_name.argtypes=(wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD)
    short_name.restype=wintypes.DWORD
    size=short_name(str(root),None,0)
    if not size: raise ctypes.WinError(ctypes.get_last_error())
    buffer=ctypes.create_unicode_buffer(size)
    if not short_name(str(root),buffer,size): raise ctypes.WinError(ctypes.get_last_error())
    alias=Path(buffer.value)
    if alias==root: pytest.skip('Filesystem provides no distinct short path alias')
    files=m.SafeFiles(alias); files.protected_paths=(alias/'private-state',)
    assert files.root==root
    files.save(alias/'saved.md','café 雪',None)
    assert files.load(alias/'saved.md').path==root/'saved.md'
    assert (root/'saved.md').read_text(encoding='utf-8')=='café 雪'
    for base in (root,alias):
        with pytest.raises(m.PathError,match='protected'):
            files.resolve(base/'private-state'/'session.json')
        with pytest.raises(m.PathError,match='escapes'):
            files.resolve(base/'..'/'outside.md')
        with pytest.raises(m.PathError,match='device names'):
            files.resolve(base/'NUL.md')

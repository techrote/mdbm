"""Distribution integrity checks independent of the builder's host platform."""
import importlib.util
from pathlib import Path
import stat
import zipfile
import pytest

spec=importlib.util.spec_from_file_location('portable_builder',Path(__file__).resolve().parents[1]/'tools'/'build_windows_portable.py')
builder=importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


@pytest.mark.parametrize('name',['../outside','/outside','C:/outside',r'folder\outside','valid/../../outside'])
def test_portable_extractor_rejects_unsafe_names_before_any_write(tmp_path,name):
    archive=tmp_path/'archive.zip'; out=tmp_path/'out'
    with zipfile.ZipFile(archive,'w') as bundle:
        bundle.writestr('valid.txt','first')
        # ZipInfo normalizes backslashes on Windows construction. Store the
        # actual untrusted spelling so the test exercises the archive reader.
        info=zipfile.ZipInfo('placeholder');info.filename=name;info.orig_filename=name
        bundle.writestr(info,'bad')
    with pytest.raises(ValueError): builder.checked_extract(archive,out)
    assert not out.exists()


def test_portable_extractor_rejects_symlinks(tmp_path):
    archive=tmp_path/'archive.zip'
    info=zipfile.ZipInfo('link');info.external_attr=(stat.S_IFLNK|0o777)<<16
    with zipfile.ZipFile(archive,'w') as bundle: bundle.writestr(info,'target')
    with pytest.raises(ValueError): builder.checked_extract(archive,tmp_path/'out')


def test_portable_extractor_keeps_ordinary_files(tmp_path):
    archive=tmp_path/'archive.zip'
    with zipfile.ZipFile(archive,'w') as bundle: bundle.writestr('library/python.zip',b'bytes')
    builder.checked_extract(archive,tmp_path/'out')
    assert (tmp_path/'out/library/python.zip').read_bytes()==b'bytes'

"""Portable fault injection for the native Windows test host's output owner."""
import collections
import ctypes
import threading
from types import SimpleNamespace

import pytest

from windows_conpty import WindowsTerminal


def test_parser_failure_keeps_draining_pseudoconsole_output():
    chunks=collections.deque([b'first frame',b'output during teardown',b'last bytes',b''])
    reads=[]; failure=ValueError('unsupported screen sequence')
    def read_file(handle,buffer,size,count,overlapped):
        value=chunks.popleft(); reads.append(value)
        ctypes.memmove(buffer,value,len(value)); count._obj.value=len(value)
        return True
    feeds=[]
    def feed(value):
        feeds.append(value); raise failure
    terminal=WindowsTerminal.__new__(WindowsTerminal)
    terminal.api=SimpleNamespace(ReadFile=read_file); terminal.output=object()
    terminal.condition=threading.Condition(); terminal.reader_error=None
    terminal.reader_done=False; terminal.transcript=''
    terminal.screen=SimpleNamespace(display=['already visible'])
    terminal.stream=SimpleNamespace(feed=feed)
    terminal._read()
    assert not chunks and reads[-1]==b'' and len(reads)==4
    assert feeds==['first frame'] and terminal.reader_error is failure
    assert terminal.reader_done and terminal.transcript=='first frameoutput during teardownlast bytes'
    with pytest.raises(AssertionError,match='ConPTY reader failed'):
        terminal.expect_screen('already visible')


def test_visible_text_does_not_hide_failed_live_screen_parser():
    terminal=WindowsTerminal.__new__(WindowsTerminal)
    terminal.condition=threading.Condition()
    terminal.reader_error=ValueError('screen parser failed')
    terminal.reader_done=False; terminal.transcript='pending teardown output'
    terminal.screen=SimpleNamespace(display=['READY'])
    with pytest.raises(AssertionError,match='screen parser failed'):
        terminal.expect_screen('READY')

"""Small native Windows pseudoconsole host for interaction regressions.

The reader drains on its own thread through teardown. This follows Microsoft's
ownership and deadlock guidance, including older ClosePseudoConsole behavior:
https://learn.microsoft.com/windows/console/creating-a-pseudoconsole-session
https://learn.microsoft.com/windows/console/closepseudoconsole

This test helper is not part of the installed runtime.
"""
from __future__ import annotations

import codecs
import ctypes as C
from ctypes import wintypes as W
import os
import subprocess
import threading
import time


class COORD(C.Structure):
    _fields_=[('X',W.SHORT),('Y',W.SHORT)]


class STARTUPINFO(C.Structure):
    _fields_=[('cb',W.DWORD),('lpReserved',W.LPWSTR),('lpDesktop',W.LPWSTR),
              ('lpTitle',W.LPWSTR),('dwX',W.DWORD),('dwY',W.DWORD),
              ('dwXSize',W.DWORD),('dwYSize',W.DWORD),('dwXCountChars',W.DWORD),
              ('dwYCountChars',W.DWORD),('dwFillAttribute',W.DWORD),
              ('dwFlags',W.DWORD),('wShowWindow',W.WORD),('cbReserved2',W.WORD),
              ('lpReserved2',C.POINTER(W.BYTE)),('hStdInput',W.HANDLE),
              ('hStdOutput',W.HANDLE),('hStdError',W.HANDLE)]


class STARTUPINFOEX(C.Structure):
    _fields_=[('StartupInfo',STARTUPINFO),('lpAttributeList',C.c_void_p)]


class PROCESS_INFORMATION(C.Structure):
    _fields_=[('hProcess',W.HANDLE),('hThread',W.HANDLE),
              ('dwProcessId',W.DWORD),('dwThreadId',W.DWORD)]


class WindowsTerminal:
    """Own one process, pseudoconsole, bounded transcript and visible screen."""
    def __init__(self, command, *, cwd, columns=100, lines=30, env=None):
        if os.name!='nt': raise RuntimeError('ConPTY requires Windows')
        import pyte
        self.api=C.WinDLL('kernel32',use_last_error=True)
        signatures={
            'CreatePipe':([C.POINTER(W.HANDLE),C.POINTER(W.HANDLE),C.c_void_p,W.DWORD],W.BOOL),
            'CreatePseudoConsole':([COORD,W.HANDLE,W.HANDLE,W.DWORD,C.POINTER(W.HANDLE)],W.LONG),
            'ResizePseudoConsole':([W.HANDLE,COORD],W.LONG),
            'ClosePseudoConsole':([W.HANDLE],None),
            'InitializeProcThreadAttributeList':([C.c_void_p,W.DWORD,W.DWORD,C.POINTER(C.c_size_t)],W.BOOL),
            'UpdateProcThreadAttribute':([C.c_void_p,W.DWORD,C.c_size_t,C.c_void_p,C.c_size_t,C.c_void_p,C.c_void_p],W.BOOL),
            'DeleteProcThreadAttributeList':([C.c_void_p],None),
            'CreateProcessW':([W.LPCWSTR,W.LPWSTR,C.c_void_p,C.c_void_p,W.BOOL,W.DWORD,
                               C.c_void_p,W.LPCWSTR,C.POINTER(STARTUPINFOEX),C.POINTER(PROCESS_INFORMATION)],W.BOOL),
            'ReadFile':([W.HANDLE,C.c_void_p,W.DWORD,C.POINTER(W.DWORD),C.c_void_p],W.BOOL),
            'WriteFile':([W.HANDLE,C.c_void_p,W.DWORD,C.POINTER(W.DWORD),C.c_void_p],W.BOOL),
            'WaitForSingleObject':([W.HANDLE,W.DWORD],W.DWORD),
            'GetExitCodeProcess':([W.HANDLE,C.POINTER(W.DWORD)],W.BOOL),
            'TerminateProcess':([W.HANDLE,W.UINT],W.BOOL),
            'CloseHandle':([W.HANDLE],W.BOOL),
        }
        for name,(args,result) in signatures.items():
            function=getattr(self.api,name); function.argtypes=args; function.restype=result
        self.input=W.HANDLE(); self.output=W.HANDLE(); self.console=W.HANDLE()
        self.process=PROCESS_INFORMATION(); self.reader=None
        self.condition=threading.Condition(); self.closed=False; self.reader_done=False
        self.reader_error=None; self.transcript=''
        self.screen=pyte.Screen(columns,lines); self.stream=pyte.Stream(self.screen)
        input_read=W.HANDLE(); output_write=W.HANDLE(); attributes=None; attributes_ready=False
        try:
            self._ok(self.api.CreatePipe(C.byref(input_read),C.byref(self.input),None,0))
            self._ok(self.api.CreatePipe(C.byref(self.output),C.byref(output_write),None,0))
            self._hresult(self.api.CreatePseudoConsole(COORD(columns,lines),input_read,output_write,0,C.byref(self.console)))
            size=C.c_size_t()
            self.api.InitializeProcThreadAttributeList(None,1,0,C.byref(size))
            if not size.value: raise C.WinError(C.get_last_error())
            attributes=C.create_string_buffer(size.value)
            self._ok(self.api.InitializeProcThreadAttributeList(attributes,1,0,C.byref(size)))
            attributes_ready=True
            self._ok(self.api.UpdateProcThreadAttribute(attributes,0,0x00020016,self.console,
                                                       C.sizeof(W.HANDLE),None,None))
            startup=STARTUPINFOEX(); startup.StartupInfo.cb=C.sizeof(startup)
            # Explicit NULL standard handles let the attached pseudoconsole
            # supply them. Without this flag Windows can duplicate pytest's
            # redirected streams despite bInheritHandles=False.
            # https://github.com/microsoft/terminal/issues/11276
            startup.StartupInfo.dwFlags=0x00000100  # STARTF_USESTDHANDLES
            startup.lpAttributeList=C.cast(attributes,C.c_void_p)
            environment={**os.environ,'TERM':'xterm-256color',**(env or {})}
            block=C.create_unicode_buffer('\0'.join(f'{key}={value}' for key,value in
                                                   sorted(environment.items(),key=lambda item:item[0].upper()))+'\0\0')
            # A batch entry needs cmd's outer /s quote pair preserved verbatim;
            # list2cmdline otherwise applies another C-runtime quote layer.
            commandline=C.create_unicode_buffer(command if isinstance(command,str) else
                                                subprocess.list2cmdline([str(arg) for arg in command]))
            self._ok(self.api.CreateProcessW(None,commandline,None,None,False,0x00080000|0x00000400,
                                             block,str(cwd),C.byref(startup),C.byref(self.process)))
            self.reader=threading.Thread(target=self._read,name='mdbm-conpty-output',daemon=True)
            self.reader.start()
        except BaseException:
            self.close(); raise
        finally:
            if attributes_ready: self.api.DeleteProcThreadAttributeList(attributes)
            for handle in (input_read,output_write):
                if handle: self.api.CloseHandle(handle)

    @staticmethod
    def _ok(value):
        if not value: raise C.WinError(C.get_last_error())

    @staticmethod
    def _hresult(value):
        if value: raise OSError(f'ConPTY HRESULT 0x{value & 0xffffffff:08x}')

    def _read(self):
        decoder=codecs.getincrementaldecoder('utf-8')('replace')
        buffer=C.create_string_buffer(16384); count=W.DWORD()
        try:
            while True:
                if not self.api.ReadFile(self.output,buffer,len(buffer),C.byref(count),None):
                    error=C.get_last_error()
                    if error not in (0,6,109,995): raise C.WinError(error)
                    break
                if not count.value: break
                text=decoder.decode(buffer.raw[:count.value])
                with self.condition:
                    self.transcript=(self.transcript+text)[-1024*1024:]
                    if self.reader_error is None:
                        try: self.stream.feed(text)
                        except BaseException as exc:
                            # The screen model may reject a terminal sequence.
                            # Continue draining so ClosePseudoConsole cannot
                            # block on a full output pipe during failed tests.
                            self.reader_error=exc
                    self.condition.notify_all()
        except BaseException as exc:
            with self.condition:
                if self.reader_error is None: self.reader_error=exc
        finally:
            with self.condition:
                self.reader_done=True; self.condition.notify_all()

    def send(self, text):
        data=text.encode('utf-8'); count=W.DWORD()
        self._ok(self.api.WriteFile(self.input,data,len(data),C.byref(count),None))
        if count.value!=len(data): raise OSError('Incomplete pseudoconsole input write')

    def expect_screen(self, text, *, present=True, timeout=15):
        deadline=time.monotonic()+timeout
        with self.condition:
            while True:
                visible='\n'.join(self.screen.display)
                if self.reader_error is not None:
                    raise AssertionError(f'ConPTY reader failed: {self.reader_error!r}\n{visible}\n'
                                         f'Raw tail: {self.transcript[-2000:]!r}') from self.reader_error
                if (text in visible)==present: return
                remaining=deadline-time.monotonic()
                if remaining<=0 or self.reader_done:
                    raise AssertionError(f'ConPTY did not display {text!r}, present={present}; '
                                         f'reader={self.reader_error!r}\n{visible}\n'
                                         f'Raw tail: {self.transcript[-2000:]!r}')
                self.condition.wait(remaining)

    def resize(self, columns, lines):
        with self.condition:
            self.screen.resize(lines=lines,columns=columns)
        self._hresult(self.api.ResizePseudoConsole(self.console,COORD(columns,lines)))

    def wait(self, timeout=15):
        result=self.api.WaitForSingleObject(self.process.hProcess,int(timeout*1000))
        if result==0x102: raise TimeoutError('ConPTY child did not exit\n'+self.transcript[-4000:])
        if result!=0: raise C.WinError(C.get_last_error())
        code=W.DWORD(); self._ok(self.api.GetExitCodeProcess(self.process.hProcess,C.byref(code)))
        return code.value

    def close(self):
        if self.closed: return
        self.closed=True
        if self.process.hProcess and self.api.WaitForSingleObject(self.process.hProcess,0)==0x102:
            self.api.TerminateProcess(self.process.hProcess,1)
            self.api.WaitForSingleObject(self.process.hProcess,5000)
        if self.console:
            # Keep output draining until the pseudoconsole finishes teardown.
            if self.reader is None and self.output:
                self.api.CloseHandle(self.output); self.output=W.HANDLE()
            self.api.ClosePseudoConsole(self.console); self.console=W.HANDLE()
        if self.reader: self.reader.join(timeout=5)
        for handle in (self.input,self.output,self.process.hThread,self.process.hProcess):
            if handle: self.api.CloseHandle(handle)

    def __enter__(self): return self
    def __exit__(self,*unused): self.close()

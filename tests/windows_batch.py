"""Quote controlled filename/option arguments for an actual cmd batch entry."""
import os
from pathlib import Path
import subprocess


def batch_command(script, *arguments, delayed=False):
    # subprocess.list2cmdline implements the C runtime grammar, whereas cmd /s
    # also strips an outer quote pair from the whole command after /c.
    # Quote every argument so cmd metacharacters are inert even without spaces.
    values=[]
    for item in (script, *arguments):
        value=str(item)
        if any(character in value for character in '"\0\r\n'):
            raise ValueError('Batch probe arguments must be ordinary filenames or options')
        trailing=len(value)-len(value.rstrip('\\'))
        values.append('"'+value+('\\'*trailing)+'"')
    shell=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'cmd.exe'
    prefix=subprocess.list2cmdline([str(shell),'/d','/s','/v:on' if delayed else '/v:off','/c'])
    return prefix+' "'+' '.join(values)+'"'

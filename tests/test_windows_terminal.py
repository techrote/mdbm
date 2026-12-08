"""Real Windows ConPTY integration; GUI terminal appearance still needs review."""
import os
import sys
import pytest
import mdbm as m

pytestmark=pytest.mark.skipif(os.name!='nt',reason='Native Windows pseudoconsole integration')


def launch(tmp_path, content='alpha beta\n'):
    from windows_conpty import WindowsTerminal
    target=tmp_path/'note.md'; target.write_text(content,encoding='utf-8')
    config=tmp_path/'mdbm.conf'
    config.write_text('schema="mdbm-config/1.0"\n[application]\nroot="."\n'
                      'state_directory=".mdbm"\n[appearance]\ntheme="minimal"\nmotion="off"\n',
                      encoding='utf-8')
    terminal=WindowsTerminal([sys.executable,m.APP_DIR/'mdbm.py','--config',config,'--no-restore',target],cwd=tmp_path)
    try: terminal.expect_screen('= note.md 1:1 EDIT')
    except BaseException: terminal.close(); raise
    return terminal,target


def test_windows_terminal_unicode_edit_save_resize_and_clean_exit(tmp_path):
    terminal,target=launch(tmp_path)
    with terminal:
        terminal.send('café 雪 ')
        terminal.expect_screen('café 雪 alpha beta')
        terminal.send('\x13')  # Ctrl+S
        terminal.expect_screen('Saved')
        terminal.resize(80,24)
        terminal.expect_screen('café 雪 alpha beta')
        terminal.send('\x11')  # Ctrl+Q
        assert terminal.wait()==0
    assert target.read_text(encoding='utf-8')=='café 雪 alpha beta\n'
    assert not (tmp_path/'.mdbm'/'lock.json').exists()


def test_windows_terminal_dirty_quit_cancel_then_discard(tmp_path):
    terminal,target=launch(tmp_path)
    with terminal:
        terminal.send('dirty')
        terminal.expect_screen('dirtyalpha beta')
        terminal.send('\x11'); terminal.expect_screen('Unsaved changes')
        terminal.send('\r'); terminal.expect_screen('Unsaved changes',present=False)
        terminal.send('\x11'); terminal.expect_screen('Unsaved changes')
        terminal.send('d'); assert terminal.wait()==0
    assert target.read_text(encoding='utf-8')=='alpha beta\n'
    assert not (tmp_path/'.mdbm'/'lock.json').exists()

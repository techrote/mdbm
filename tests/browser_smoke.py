"""Real Chromium smoke for the WebAssembly workspace and browser storage."""
import functools, http.server, threading
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
handler=functools.partial(http.server.SimpleHTTPRequestHandler,directory=str(ROOT/'dist'/'web'))
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
errors=[]
try:
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        ctx=browser.new_context(viewport={'width':1440,'height':900},accept_downloads=True)
        page=ctx.new_page()
        page.on('pageerror',lambda e: errors.append(str(e)))
        page.on('console',lambda msg: print('browser:',msg.type,msg.text) if msg.type in ('warning','error') else None)
        page.goto('http://127.0.0.1:'+str(server.server_port)+'/',wait_until='domcontentloaded')
        page.wait_for_function("document.body.dataset.ready==='true' || !document.getElementById('retry').hidden",timeout=180000)
        if page.locator('body').get_attribute('data-ready')!='true':
            raise AssertionError(page.locator('#loading-text').inner_text())
        assert 'themes' in page.locator('#version').inner_text()
        page.wait_for_function("document.querySelector('#screen').dataset.text.includes('MDBM quick start')")
        print('READY',page.locator('#version').inner_text())
        page.locator('#files').set_input_files({'name':'browser-test.md','mimeType':'text/plain','buffer':b'# Browser test\n\n- [x] Markdown\n\nOriginal text.\n'})
        page.wait_for_function("document.querySelector('#screen').dataset.text.includes('browser-test.md')")
        page.locator('button[data-command="file.new"]').click()
        page.wait_for_function("document.querySelector('#screen').dataset.text.toLowerCase().includes('untitled')")
        page.keyboard.type('browser proof 123')
        page.wait_for_function("document.querySelector('#screen').dataset.text.includes('browser proof 123')")
        with page.expect_download(timeout=20000) as d:
            page.locator('#export').click()
        assert d.value.path().read_bytes()==b'browser proof 123'
        page.locator('button[data-command="file.save"]').click()
        page.wait_for_function("document.querySelector('#screen').dataset.text.toLowerCase().includes('save as')")
        page.keyboard.press('Control+a')
        page.keyboard.type('browser-new.md')
        page.keyboard.press('Enter')
        page.wait_for_function("document.querySelector('#screen').dataset.text.includes('browser-new.md')",timeout=20000)
        page.locator('button[data-command="theme.choose"]').click()
        page.wait_for_function("document.querySelector('#screen').dataset.text.toLowerCase().includes('theme')")
        page.keyboard.press('Escape')
        page.wait_for_function("document.querySelector('#storage').textContent.includes('saved in browser')",timeout=20000)
        page.screenshot(path=str(ROOT/'dist'/'browser-workspace.png'))
        page.reload(wait_until='domcontentloaded')
        page.wait_for_function("document.body.dataset.ready==='true' || !document.getElementById('retry').hidden",timeout=180000)
        if page.locator('body').get_attribute('data-ready')!='true':
            raise AssertionError(page.locator('#loading-text').inner_text())
        page.wait_for_function("document.querySelector('#screen').dataset.text.includes('browser proof 123')",timeout=20000)
        assert not errors,errors
        print('PASS: actual Python workspace, import, new, edit, download, Save As, theme menu, durable reload')
        browser.close()
finally:
    server.shutdown()

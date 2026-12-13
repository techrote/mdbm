"""Browser host for MDBM. No native terminal, shared-disk locks or process launching."""
import base64
import codecs
import dataclasses
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
import mdbm as m

ROOT = Path('/workspace')
APP = Path('/runtime')
MAX_FILE = 4 * 1024 * 1024
MAX_STATE = 24 * 1024 * 1024
ws = None
last_preview = None
last_snapshot = None
external_link = None

class BrowserFiles(m.SafeFiles):
    """Private single-worker filesystem: no other process can access these files."""
    def save(self, path, text, expected, newline='\n', bom=False):
        p = self.resolve(path)
        if not p.parent.is_dir():
            raise m.PathError('Destination directory does not exist.')
        raw = (codecs.BOM_UTF8 if bom else b'') + text.replace('\n', newline).encode('utf-8')
        if len(raw) > self.max_bytes:
            raise m.PathError('File exceeds the browser workspace size limit.')
        if self.fingerprint(p) != expected:
            raise m.ConflictError('Destination changed; review before overwriting.')
        fd, name = tempfile.mkstemp(prefix='.mdbm-save-', dir=p.parent)
        tmp = Path(name)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw)
            if self.fingerprint(p) != expected:
                raise m.ConflictError('Destination changed during save.')
            # MEMFS is owned exclusively by this worker, so the final checked
            # rename cannot race a second writer. Do not weaken desktop SafeFiles.
            os.replace(tmp, p)
            return self.fingerprint(p)
        finally:
            if tmp.exists():
                tmp.unlink()

    def move(self, source, destination):
        src, dst = self.resolve(source), self.resolve(destination)
        if dst.exists() or not dst.parent.is_dir() or dst.is_relative_to(src):
            raise m.PathError('Destination exists, is invalid, or lies inside the source.')
        if not src.exists():
            raise m.PathError('Source does not exist.')
        src.rename(dst)
        return dst

    def trash(self, path):
        raise m.PathError('System trash is unavailable in the browser. Export valuable documents first.')

def browser_request(self, url, limit):
    """Public read-only API transport, isolated to the browser worker."""
    from urllib.parse import urlsplit
    from js import XMLHttpRequest
    try:
        p = urlsplit(url)
        if p.scheme != 'https' or p.netloc != 'api.github.com' or not p.path.startswith('/repos/') or p.fragment:
            raise m.GitHubError('Only the public GitHub Contents API is permitted.')
        xhr = XMLHttpRequest.new()
        xhr.open('GET', url, False)
        xhr.timeout = 8000
        xhr.responseType = 'arraybuffer'
        xhr.setRequestHeader('Accept', 'application/vnd.github+json')
        xhr.send()
        if xhr.status != 200:
            raise m.GitHubError('GitHub API returned HTTP ' + str(xhr.status) + ' (public read-only mode).')
        if xhr.responseURL != url:
            raise m.GitHubError('Redirected GitHub responses are not accepted.')
        if xhr.response.byteLength > limit:
            raise m.GitHubError('GitHub response exceeds the size budget.')
        from js import Uint8Array
        raw = bytes(Uint8Array.new(xhr.response).to_py())
        data = json.loads(raw.decode('utf-8'))
        pending = [(data, 0)]
        budget = 100000
        while pending:
            node, depth = pending.pop()
            if not isinstance(node, (dict, list)):
                continue
            budget -= len(node)
            if depth > 64 or budget < 0:
                raise m.GitHubError('GitHub JSON exceeds the structure budget.')
            children = node.values() if isinstance(node, dict) else node
            pending.extend((v, depth+1) for v in children if isinstance(v, (dict, list)))
        return data
    except m.GitHubError:
        raise
    except Exception:
        raise m.GitHubError('GitHub could not be read through the browser network. Cached documents remain usable.') from None

def link(url, *args, **kwargs):
    global external_link
    from urllib.parse import urlsplit
    if urlsplit(url).scheme in ('https','http'):
        external_link = url
    return True

def safe_status(message):
    ws.status(message, True)

def unavailable(label):
    return lambda p: safe_status(label)

# Previous shipped example bytes. Never rewrite a modified file or dirty draft.
EXAMPLE_PREVIOUS_SHA256 = {
    'tour.md': '5d2b4361a0026c53a3bf4cba4bb500504508375fdb35392cf2ffeaf2ed32e08b',
    'continuation-tour.md': '0fb13eecadb873b3ffad89f9e2e680fd2b8de4862b5801de53a7eb9306af29cc',
}

def update_bundled_examples(data):
    """Update untouched examples in a saved browser workspace."""
    if not isinstance(data, dict) or data.get('schema') != 1:
        return 0
    files, documents = data.get('files'), data.get('documents')
    if not isinstance(files, dict) or not isinstance(documents, list):
        return 0
    updated = 0
    for name, old_sha in EXAMPLE_PREVIOUS_SHA256.items():
        encoded = files.get(name)
        if not isinstance(encoded, str):
            continue
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            continue
        if m.hashlib.sha256(raw).hexdigest() != old_sha:
            continue
        old = raw.decode('utf-8')
        affected = [rec for rec in documents if isinstance(rec, dict)
                    and rec.get('path') in (name, str(ROOT/name))]
        # Reject any record whose source, dirty state or file format differs.
        if any(rec.get('dirty') is not False or rec.get('text') != old
               or rec.get('github') or rec.get('bom')
               or rec.get('newline', '\n') != '\n' for rec in affected):
            continue
        fresh = (APP/'examples'/name).read_bytes()
        text = fresh.decode('utf-8')
        if len(fresh)>MAX_FILE or fresh == raw:
            continue
        files[name] = base64.b64encode(fresh).decode('ascii')
        for rec in affected:
            rec['text'] = text
        updated += 1
    return updated

def configure(saved=None):
    global ws, last_preview, last_snapshot
    ROOT.mkdir(exist_ok=True)
    config = m.load_config(APP/'mdbm.conf')
    config.data['application'].update(root=str(ROOT), state_directory=str(ROOT/'.mdbm'), max_file_mib=4)
    config.data['appearance']['theme_directories'] = [str(APP/'themes')]
    config.data['capabilities']['colour_depth'] = 'truecolour'
    config.data['scripts']['allowlist'] = []
    config.data['session']['fps'] = 10
    if not m.HAVE_MDIT_PLUGINS:
        raise RuntimeError('The release Markdown plugins did not load.')
    m.SafeFiles = BrowserFiles
    m.GitHubClient._request_json = browser_request
    m.webbrowser.open = link
    ws = m.Workspace(config, theme_id='quiet-study', persist=False, restore=False)
    ws.change_root = lambda p: safe_status('Browser workspace root is fixed. Use Import to add files.')
    for cid, message in {
        'file.root':'Browser workspace root is fixed. Use Import.',
        'file.quit':'Use the browser tab controls; workspace autosave is separate.',
        'recovery.inventory':'Browser autosave replaces the native recovery inventory. Export important files.',
        'recovery.cleanup':'Native recovery storage is not used in the browser.',
        'file.trash':'System trash is unavailable in a browser.',
        'script.choose':'Native script execution is unavailable in a browser.',
        'script.cancel':'Native script execution is unavailable in a browser.'
    }.items():
        if cid in ws.registry.commands:
            ws.registry.commands[cid] = dataclasses.replace(ws.registry.commands[cid], callback=unavailable(message))
    # All browser persistence is a separate, validated single-workspace snapshot.
    if saved:
        try:
            data = json.loads(saved)
            updated = update_bundled_examples(data)
            restore(data)
            ws.status('Bundled examples updated' if updated else 'Browser workspace restored')
        except Exception as exc:
            ws.status('Previous browser workspace could not be restored: '+m.display_text(exc), True)
            raise
    else:
        for name in ('tour.md','continuation-tour.md'):
            src=APP/'examples'/name
            if src.is_file(): (ROOT/name).write_bytes(src.read_bytes())
        if (ROOT/'tour.md').is_file(): ws.open_path(ROOT/'tour.md')
    ws._invalidate_tree()
    last_preview = None
    last_snapshot = None
    return {'version':m.VERSION,'themes':len(ws.catalog.compiled),'plugins':m.HAVE_MDIT_PLUGINS}

def restore(data):
    if data.get('schema') != 1 or not isinstance(data.get('files'),dict):
        raise ValueError('Unsupported browser snapshot.')
    if len(data['files']) > 256:
        raise ValueError('Too many saved files.')
    total=0
    for relative, encoded in data['files'].items():
        p=ws.files.resolve(relative)
        raw=base64.b64decode(encoded,validate=True); total+=len(raw)
        if len(raw)>MAX_FILE or total>MAX_STATE:
            raise ValueError('Saved workspace exceeds limits.')
        p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(raw)
    session=data['session']
    ws.set_theme(session.get('theme','quiet-study'))
    ws._restore_appearance(session.get('appearance_preferences'))
    ws._restore_layout(session)
    docs=[]
    for rec in data.get('documents',[])[:m.MAX_OPEN_DOCUMENTS]:
        text=rec['text']
        size=len(text.encode('utf-8')); total+=size
        if size>MAX_FILE or total>MAX_STATE:
            raise ValueError('Saved documents exceed limits.')
        path=ws.files.resolve(rec['path']) if rec.get('path') else None
        doc=m.DocumentModel(text,path)
        doc.newline=rec.get('newline','\n') if rec.get('newline') in ('\r','\r\n','\n') else '\n'
        doc.bom=rec.get('bom') is True
        doc.cursor=max(0,min(len(text),int(rec.get('cursor',0))))
        anchor=rec.get('anchor')
        doc.anchor=max(0,min(len(text),anchor)) if type(anchor) is int else None
        if rec.get('dirty'):
            # Preserve the saved baseline rather than marking recovered edits clean.
            doc._baseline=m.hashlib.sha256(b'').hexdigest() if not text else 'browser-unsaved'
            if not text: doc._baseline='browser-unsaved'
        if path and path.is_file():
            doc.fingerprint=ws.files.fingerprint(path)
        state=ws._make_document_state(doc,rec.get('id'),rec.get('record'))
        if rec.get('github'):
            state.github=m.GitHubLocation(**rec['github'])
            doc.readonly=True; doc.mark_saved()
        docs.append(state)
    if docs:
        ws.documents=docs
        active=next((s for s in docs if s.id==session.get('active_document')),docs[0])
        ws._bind_document_state(active)
    ws._invalidate_tree()

def snapshot():
    global last_snapshot
    session=ws.session_data()
    files={}
    total=0
    for p in sorted(ROOT.rglob('*')):
        if p.is_file() and not p.is_symlink() and '.mdbm' not in p.relative_to(ROOT).parts:
            if len(files)>=256:
                raise m.MDBMError('Browser workspace has more than 256 files. Export files.')
            raw=p.read_bytes(); total+=len(raw)
            if len(raw)>MAX_FILE or total>MAX_STATE: raise m.MDBMError('Browser storage limit reached. Export your documents.')
            files[str(p.relative_to(ROOT))]=base64.b64encode(raw).decode('ascii')
    records={r['id']:r for r in session['documents']}
    documents=[]
    for state in ws.documents:
        d=state.doc
        total+=len(d.text.encode('utf-8'))
        if total>MAX_STATE: raise m.MDBMError('Browser storage limit reached. Export your documents.')
        documents.append(dict(id=state.id,text=d.text,path=str(d.path) if d.path else None,
          dirty=d.dirty,newline=d.newline,bom=d.bom,cursor=d.cursor,anchor=d.anchor,
          github=dataclasses.asdict(state.github) if state.github else None,record=records.get(state.id,{})))
    record=json.dumps(dict(schema=1,files=files,session=session,documents=documents),ensure_ascii=False,separators=(',',':'))
    if record==last_snapshot: return None
    last_snapshot=record
    return record

def import_file(name, encoded):
    if not isinstance(name,str) or len(name)>180 or name in ('','.','..') or '/' in name or '\\' in name or any(m.unsafe_codepoint(c) for c in name):
        raise m.PathError('Unsupported filename.')
    if not m.is_markdown(name) and not name.lower().endswith(('.txt','.nfo')):
        raise m.PathError('Choose a Markdown, text or NFO document.')
    raw=base64.b64decode(encoded,validate=True)
    if len(raw)>MAX_FILE: raise m.PathError('Browser import limit is 4 MiB per file.')
    raw.decode('utf-8-sig')
    p=ws.files.resolve(name)
    suffix=p.suffix; stem=p.stem; i=1
    while p.exists():
        p=ws.files.resolve(stem+' ('+str(i)+')'+suffix); i+=1
    p.write_bytes(raw)
    ws._invalidate_tree()
    ws.open_path(p)
    ws.status('Imported '+p.name+' into browser workspace')

def export_file():
    d=ws.doc
    name=d.path.name if d.path else (Path(ws._active_state().github.path).name if ws._active_state().github and ws._active_state().github.path else 'untitled.md')
    if not name: name='document.md'
    raw=(codecs.BOM_UTF8 if d.bom else b'')+d.text.replace('\n',d.newline).encode('utf-8')
    return dict(name=name,data=base64.b64encode(raw).decode('ascii'))

def event(e):
    global external_link
    kind=e['type']
    try:
        if kind=='key':
            key=e['key']
            command=next((c.id for c in ws.registry.commands.values() if key in c.keys),None)
            if command: ws.handle_key(key,command)
        elif kind=='text': ws.handle_text(e['text'],paste=bool(e.get('paste')))
        elif kind=='command': ws.dispatch(e['id'])
        elif kind=='mouse': ws.mouse(e['event'],int(e['x']),int(e['y']),e.get('button','left'),bool(e.get('shift')))
        elif kind=='focus': ws.terminal_focus(bool(e['focused']))
        elif kind=='import': import_file(e['name'],e['data'])
        elif kind=='export': return {'download':export_file()}
        elif kind=='github': ws.open_target(e['url'])
    except (m.MDBMError,m.GitHubError,OSError,ValueError,UnicodeError) as exc:
        ws.status(m.display_text(exc),True)
    result={}
    if external_link:
        result['external']=external_link; external_link=None
    return result

def frame(width,height):
    global last_preview
    ws.tick_once()
    canvas=ws.frame(width,height)
    key=(ws.active_document_id,ws.doc.generation,ws.preview_width,ws.config.ascii)
    if key!=last_preview:
        ws.parse_sync()
        last_preview=key
        canvas=ws.frame(width,height)
    depth=ws.config.depth
    styles=[]; ids={}; rows=[]
    for y in range(canvas.height):
        row=[]
        for cell in canvas.cells[y*canvas.width:(y+1)*canvas.width]:
            ink=cell.ink
            if ink not in ids:
                fg,bg=ink.fg or '#d4d4d4',ink.bg or '#000000'
                if depth=='mono':
                    fg,bg=('#000000','#e5e5e5') if ink.mono_reverse else ('#e5e5e5','#000000')
                else: fg,bg=m.quantize(fg,depth),m.quantize(bg,depth)
                ids[ink]=len(styles); styles.append([fg,bg,ink.bold,ink.italic,ink.underline,ink.dim,ink.strike])
            row.append([cell.glyph,ids[ink],cell.continuation])
        rows.append(row)
    return json.dumps(dict(rows=rows,styles=styles,cursor=[ws.screen_cursor.x,ws.screen_cursor.y] if ws.show_cursor else None,
        width=canvas.width,height=canvas.height,status=ws.notice,error=ws.notice_error,theme=ws.theme.id,
        dirty=any(s.doc.dirty for s in ws.documents),animate=bool(ws.theme.animations and ws.config.motion not in ('off','reduced')),
        plain=canvas.plain()),ensure_ascii=False,separators=(',',':'))

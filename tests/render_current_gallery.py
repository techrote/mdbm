"""Capture the actual MDBM controller/compositor. Remote scenes use an offline API fixture."""
import asyncio, base64, hashlib, json, os, sys, tempfile, urllib.parse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import mdbm as m
from PIL import Image, ImageDraw, ImageFont
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'docs/screenshots/current'
SOURCE='''# Workshop notebook

Measurements and assembly notes for the guide bracket.

## Bench notes

- [x] Record the measurements.
- [ ] Check the fit.
  - [ ] Keep the original drawing.

| Part | Width |
| --- | ---: |
| Guide | 24 mm |
| Bracket | 16 mm |

## Reading notes

The source and rendered page stay together. A note can point elsewhere.[^fit]

### Links

[Next document](notes.md) · [Return to top](#workshop-notebook)

[^fit]: Leave enough clearance to remove the part without force.

```python
clearance = 0.4
print(f"Clearance: {clearance} mm")
```
'''
RECORDS=[]

def save_canvas(canvas, destination, depth):
    fonts=Path('/usr/share/fonts/truetype/dejavu')
    normal=ImageFont.truetype(str(fonts/'DejaVuSansMono.ttf'),16)
    bold=ImageFont.truetype(str(fonts/'DejaVuSansMono-Bold.ttf'),16)
    oblique=ImageFont.truetype(str(fonts/'DejaVuSansMono-Oblique.ttf'),16)
    bold_oblique=ImageFont.truetype(str(fonts/'DejaVuSansMono-BoldOblique.ttf'),16)
    cw,ch=10,21; img=Image.new('RGB',(canvas.width*cw,canvas.height*ch),'#0b0d12'); draw=ImageDraw.Draw(img)
    def colours(ink):
        if depth=='mono': fg,bg=('#111111','#e6e6e6') if ink.mono_reverse else ('#e6e6e6','#111111')
        else: fg,bg=m.quantize(ink.fg or '#dce1e8',depth),m.quantize(ink.bg or '#0b0d12',depth)
        if ink.dim: fg='#'+''.join(f'{round((a+b)/2):02x}' for a,b in zip(m.rgb(fg),m.rgb(bg)))
        return fg,bg
    for y in range(canvas.height):
        for x in range(canvas.width):
            cell=canvas.get(x,y); fg,bg=colours(cell.ink)
            draw.rectangle((x*cw,y*ch,(x+1)*cw-1,(y+1)*ch-1),fill=bg)
    for y in range(canvas.height):
        for x in range(canvas.width):
            cell=canvas.get(x,y)
            if cell.continuation: continue
            ink=cell.ink; fg,bg=colours(ink)
            font=(bold_oblique if ink.bold else oblique) if ink.italic else (bold if ink.bold else normal)
            draw.text((x*cw,y*ch-1),cell.glyph,font=font,fill=fg)
            for flag,offset in ((ink.underline,18),(ink.strike,10)):
                if flag: draw.line((x*cw,y*ch+offset,(x+1)*cw-1,y*ch+offset),fill=fg)
    img.save(destination)

def workspace(root):
    root.mkdir(parents=True)
    (root/'notebook.md').write_text(SOURCE,encoding='utf-8')
    (root/'notes.md').write_text('# Design notes\n\nCheck the fit before printing.\n\n## Next steps\n\n- Record the measurements.\n- Keep the original drawing.\n',encoding='utf-8')
    (root/'archive').mkdir()
    cfg=m.load_config(root/'mdbm.conf',raw={'schema':'mdbm-config/1.0','application':{'root':str(root),'state_directory':str(root/'.mdbm')},'appearance':{'theme':'quiet-study','seed':10841,'motion':'off'},'capabilities':{'colour_depth':'truecolour'}})
    w=m.Workspace(cfg,restore=False,persist=False); w.set_document(m.DocumentModel.loaded(w.files.load('notebook.md')))
    w.clock=6.; w.session_seed=10841; return w

def shot(w,name,caption,width=120,height=36):
    w.frame(width,height); w.parse_sync(w.preview_width); c=w.frame(width,height)
    assert not w.registry.parity_errors(w.hits), name
    path=OUT/(name+'.png'); save_canvas(c,path,w.config.depth); path.with_suffix('.txt').write_text(c.plain()+'\n',encoding='utf-8')
    RECORDS.append(dict(file=path.name,caption=caption,geometry=[width,height],theme=w.theme.id,depth=w.config.depth,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    print(name,flush=True)

def fixture(w):
    def file(text):
        raw=text.encode(); return {'type':'file','encoding':'base64','content':base64.b64encode(raw).decode(),'size':len(raw)}
    def get(url,limit):
        path=urllib.parse.urlsplit(url).path; prefix='/repos/example/workshop'
        if path==prefix: return {'default_branch':'main'}
        path=path.removeprefix(prefix+'/contents')
        if path in ('','/'): return [{'type':'dir','path':'docs'},{'type':'file','path':'README.md'}]
        if path=='/docs': return [{'type':'file','path':'docs/guide.md'}]
        if path=='/README.md': return file('# Workshop project\n\nPublic Markdown documentation.\n\n## Start here\n\n[Assembly guide](docs/guide.md)\n\n- [x] Read the overview\n- [ ] Review the guide\n\n> Offline Contents API fixture for this gallery.\n')
        if path=='/docs/guide.md': return file('# Assembly guide\n\nCheck the fit before tightening.\n\n[Repository overview](../README.md)\n')
        raise AssertionError(url)
    w.github._request_json=get

def main():
    assert m.HAVE_MDIT_PLUGINS
    OUT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mdbm-gallery-') as tmp:
        base=Path(tmp); w=workspace(base/'desk'); w.open_path('notes.md'); w.activate_document(w.documents[0].id)
        for preset in ('default','writing','reading','review'):
            w.apply_workspace(preset); shot(w,'layout-'+preset,preset.title()+' workspace')
        w.set_theme('polar-blueprint'); shot(w,'hero','Reading and editing together',112,42); w.set_theme('quiet-study'); w.save_workspace('Workshop review'); w.choose_workspace(); shot(w,'workspace-presets','Built-in and saved workspace presets'); w.escape()
        w.toggle_maximize(m.Tile.VIEW); shot(w,'maximize-view','Maximized preview'); w.toggle_maximize()
        w.doc.move_to(w.doc.text.index('Record the measurements')); w.doc.move_to(w.doc.cursor+len('Record the measurements'),True); shot(w,'source-selection','Source selection in the Review workspace'); w.doc.anchor=None; w.choose_document(); shot(w,'document-switcher','Switch among open tabs'); w.escape()
        w.search_documents('measurements'); shot(w,'search-open-documents','Search across open documents'); w.escape()
        w.doc.move_to(len(w.doc.text)); w.doc.insert('\n## Revision\n\nCheck the guide again after assembly.\n'); w.activate_document(w.documents[1].id); w.doc.move_to(len(w.doc.text)); w.doc.insert('\n- Confirm the clearance.\n')
        w.save_all(); assert all(not d.doc.dirty for d in w.documents); shot(w,'save-all','Both changed documents saved')
        w.activate_document(w.documents[0].id); w.doc.move_to(0); w.ensure_caret_visible(); w.dispatch('edit.replace'); shot(w,'replace','Find and replace'); w.overlays[-1].editor.insert('measurements'); w.overlay_accept(); w.overlays[-1].editor.insert('dimensions'); w.overlay_accept(); shot(w,'replace-confirm','Review the replacement and Undo availability'); w.escape()
        w.open_palette(); w.overlays[-1].editor.insert('workspace'); w.palette_items(w.overlays[-1]); shot(w,'command-palette','Filter commands by name'); w.escape()
        w.choose_theme(); shot(w,'theme-picker','Preview and select a theme'); w.escape()
        w.choose_appearance(); shot(w,'appearance-controls','Live appearance and accessibility settings',100,30)
        for cmd in ('theme.high_contrast','theme.reduced_motion','theme.motion','theme.ascii','theme.colour_depth','theme.spacing','theme.immersive'): w.dispatch(cmd)
        shot(w,'appearance-preview','Changed preferences before Apply',100,30); w.escape(); assert not w.config.ascii
        w.choose_appearance(); w.dispatch('theme.high_contrast'); w.apply_appearance(); shot(w,'high-contrast','High contrast applied')
        w.dispatch('theme.high_contrast'); w.dispatch('theme.ascii'); shot(w,'ascii','ASCII display'); w.dispatch('theme.ascii')
        for _ in range(3):
            w.dispatch('theme.colour_depth'); shot(w,'colour-'+w.config.depth,'Colour depth '+w.config.depth)
        w.dispatch('theme.colour_depth'); w.dispatch('theme.colour_depth'); shot(w,'colour-truecolour','Truecolour display')
        w.set_theme('neon-circuitry'); w.dispatch('theme.immersive')
        for _ in range(4):
            w.dispatch('theme.motion'); shot(w,'motion-'+w.config.motion,'Motion intensity '+w.config.motion)
        shot(w,'decorative-theme','Decorative theme with behind-content art'); w.dispatch('theme.immersive'); w.set_theme('quiet-study')
        for _ in range(3):
            w.dispatch('theme.spacing'); shot(w,'spacing-'+str(w.config.get('artspace','outer')[0]),'Outer spacing: '+str(w.config.get('artspace','outer')[0])+' cells')
        w.dispatch('navigate.contents_filter'); w.overlays[-1].editor.insert('Reading'); w.overlay_accept(); shot(w,'contents-filter','Filter the document outline'); w.filter_contents('')
        w.apply_workspace('reading'); w.frame(120,36); w.parse_sync(w.preview_width); w.activate_link('#links'); shot(w,'heading-navigation','Navigate to a heading in the preview')
        w.apply_workspace('review')
        w.apply_workspace('review'); w.set_layout('focus',m.Tile.VIEW); shot(w,'compact-reading','Compact reading layout',40,12)
        w.doc.move_to(len(w.doc.text)); w.doc.insert('\nAn unsaved revision.\n'); w.request_quit(); assert w.overlays[-1].title=='Unsaved changes'; shot(w,'compact-save-guard','Unsaved changes at compact size',40,12); w.escape()
        w=workspace(base/'github'); fixture(w); w.apply_workspace('default'); w.dispatch('file.open_github'); shot(w,'github-url','Open a GitHub Markdown URL'); w.escape()
        w.open_target('https://github.com/example/workshop'); assert w._active_state().github.directory
        w.tree_activate(0); shot(w,'github-repository','Public repository index and expanded tree (offline fixture)')
        w.open_target('https://github.com/example/workshop/blob/main/README.md'); assert w.doc.readonly; shot(w,'github-readonly','Read-only GitHub Markdown (offline fixture)')
        w.open_menu('File'); shot(w,'github-file-menu','Remote document actions and disabled writes'); w.escape()
        w.activate_link('docs/guide.md'); assert w._active_state().github.path=='docs/guide.md'; shot(w,'github-relative-link','Relative Markdown link opens another remote tab')
        w.refresh_github(); assert w.doc.readonly; shot(w,'github-refresh','Refresh remote document')
        def offline(*args): raise m.GitHubError('Offline fixture')
        w.github._request_json=offline; w.refresh_github(); assert 'stale cache' in w.notice; shot(w,'github-offline','Refresh failure falls back to stale cached content')
        original=w.doc; w.copy_github_to_local(); w.doc.insert('Local annotations\n\n'); assert original.readonly and w.doc.dirty
        w.save(); shot(w,'github-local-copy','Editable local copy with ordinary Save As'); w.overlays[-1].editor=m.DocumentModel('assembly-copy.md'); w.overlay_accept(); assert (w.files.root/'assembly-copy.md').is_file()
        w=workspace(base/'recovery'); w.apply_workspace('review'); w.store=m.StateStore(w.files.root/'.mdbm')
        try:
            for i in range(3):
                w.doc.move_to(len(w.doc.text)); w.doc.insert('\nDraft note '+str(i+1)+': recheck the measurements.\n'); name='recovery-'+f'{i+1:032x}'+'.json'; w.store.write(name,w.recovery_data()); os.utime(w.store.directory/name,(1796544000+i*900,1796544000+i*900))
            w.store.close(); w.store=m.StateStore(w.files.root/'.mdbm'); w.show_recovery_inventory(); shot(w,'recovery-inventory','Retained snapshots and storage inventory')
            w.inspect_recovery(name); shot(w,'recovery-inspect','Inspect a snapshot before restoring or discarding'); w.escape()
            # Restore into a clean buffer from an actual archived edit; verify original disk bytes.
            w.set_document(m.DocumentModel.loaded(w.files.load('notebook.md'))); w.show_recovery_inventory(); w.inspect_recovery(name)
            index=next(i for i,a in enumerate(w.overlays[-1].actions) if a[0]=='Restore'); w.overlay_action({'row':index}); shot(w,'recovery-restored','Restored unsaved text, with source file unchanged')
            assert 'Draft note 3:' in w.doc.text and (w.files.root/'notebook.md').read_text()==SOURCE
            w.show_recovery_inventory(); old='recovery-'+f'{1:032x}'+'.json'; w.inspect_recovery(old)
            index=next(i for i,a in enumerate(w.overlays[-1].actions) if a[0]=='Discard snapshot'); w.overlay_action({'row':index}); shot(w,'recovery-discarded','Discard a retained archive without touching source files'); assert not (w.store.directory/old).exists()

        finally: w.store.close()
        w=workspace(base/'script'); w.apply_workspace('review')
        script_path=ROOT/'gallery_fit_check.py'
        assert not script_path.exists()
        with script_path.open('x',encoding='utf-8') as script:
            script.write("import sys, time\nprint('Checking fit: 24 mm guide', flush=True)\nprint('Argument:', sys.argv[1], flush=True)\nif 'hold' in sys.argv: time.sleep(30)\n")
        try:
            w.config.data['scripts']['allowlist']=[script_path.name]
            w.script_arguments(script_path); shot(w,'script-arguments','Arguments for an explicitly allowlisted script'); w.overlays[-1].editor=m.DocumentModel('["workshop check"]'); w.overlay_accept(); shot(w,'script-confirm','Confirm trusted code before running')
            async def scripts():
                w.overlay_action({'row':0}); await asyncio.wait_for(w.script_task,5); assert w.script_runner.returncode==0 and 'workshop check' in w.script_runner.output
                shot(w,'script-output','Actual captured output from a trusted local script'); w.escape()
                w.start_script(script_path,['workshop check','hold'])
                for _ in range(200):
                    if 'workshop check' in w.script_runner.output: break
                    await asyncio.sleep(.01)
                assert w.script_runner.running and 'workshop check' in w.script_runner.output
                shot(w,'script-running','A running script exposes cancellation'); w.cancel_script(); await asyncio.wait_for(w.script_task,5); assert w.script_runner.cancelled
                shot(w,'script-cancelled','Cancelled invocation after process cleanup'); w.escape()
            asyncio.run(scripts())
        finally: script_path.unlink()
        w=workspace(base/'unicode'); w.apply_workspace('writing')
        w.set_document(m.DocumentModel('# Long line\n\n'+'café · measurements · '*10000+'end of line\n'))
        w.doc.move_to(len(w.doc.text)-12); w.frame(120,30); w.ensure_caret_visible(); shot(w,'long-line','Caret at the far end of a long Unicode line',120,30)
        w=workspace(base/'limits'); w.apply_workspace('review'); large=w.files.root/'long-source.md'; large.write_text('A long delimiter run: '+ '*' * 700_000,encoding='utf-8'); w.set_document(m.DocumentModel.loaded(w.files.load(large))); shot(w,'preview-budget','Oversized preview keeps source editable'); assert w.parsed.diagnostics==('Preview token budget reached; source remains editable.',)
    manifest={'scope':__doc__,'runtime_sha256':hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest(),'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'scenes':RECORDS}
    (OUT/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    groups=[
        ('Workspace and layout',('hero','layout-default','layout-writing','layout-reading','layout-review','workspace-presets','maximize-view','compact-reading')),
        ('Editing and navigation',('source-selection','document-switcher','search-open-documents','save-all','replace','replace-confirm','command-palette','contents-filter','heading-navigation','long-line','preview-budget')),
        ('Appearance',('theme-picker','appearance-controls','appearance-preview','high-contrast','ascii','colour-256','colour-16','colour-mono','colour-truecolour','motion-reduced','motion-normal','motion-high','motion-off','decorative-theme','spacing-0','spacing-2','spacing-4')),
        ('GitHub documents',('github-url','github-repository','github-readonly','github-file-menu','github-relative-link','github-refresh','github-offline','github-local-copy')),
        ('Recovery and safe exit',('recovery-inventory','recovery-inspect','recovery-restored','recovery-discarded','compact-save-guard')),
        ('Trusted local scripts',('script-arguments','script-confirm','script-output','script-running','script-cancelled')),
    ]
    by_name={Path(r['file']).stem:r for r in RECORDS}
    intro=('# MDBM workspace gallery\n\n'
           'These are captures of the actual controller and composed cells at the merged runtime. '
           'The renderer uses DejaVu Sans Mono and reference terminal palettes; the GitHub scenes use an offline Contents API fixture. '
           'A static frame can show a motion setting, not its time-dependent behavior. No native GUI-terminal acceptance is implied.\n\n'
           'Reproduce with `python tests/render_current_gallery.py` after installing the declared runtime dependencies and Pillow on a system with DejaVu Sans Mono. '
           'Each PNG has a matching text capture; the [manifest](manifest.json) identifies source and image hashes.\n\n')
    content=[intro]
    for title, names in groups:
        r=by_name[names[0]]
        content.append('## '+title+'\n\n!['+r['caption']+']('+r['file']+')\n\n')
        content.append('| Capture | Text |\n| --- | --- |\n')
        for name in names:
            r=by_name[name]; content.append('| ['+r['caption']+']('+r['file']+') | [cells]('+name+'.txt) |\n')
        content.append('\n')
    assert {n for _,ns in groups for n in ns}==set(by_name)
    (OUT/'README.md').write_text(''.join(content),encoding='utf-8')

if __name__=='__main__': main()

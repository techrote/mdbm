"""Render December review scenes from actual MDBM cells (optional Pillow tool).

All documents are deterministic local fixtures. The remote scene uses an
explicit offline model and does not fetch a repository or image. These are
compositor views in DejaVu Sans Mono, not native-terminal screenshots.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import mdbm as m
from render_workspace_tools import save_canvas


SOURCE='''# Review desk

Read the page, keep a source selection, and return to your own tab position.

## Today's checklist

- [x] Open the command palette.
- [x] Keep source and preview together.
- [ ] Save a working copy.

## Notes with destinations

This sentence has a note.[^review] Its heading remains independent.

### fn-1

[Return to the authored heading](#fn-1).

[^review]: A footnote has its own target and a return link.

## Code stays text

```python
message = "Make room for words."
print(message)
```

> Edits, reading positions and navigation belong to their document.
'''


def workspace(root:Path):
    root.mkdir(parents=True)
    (root/'notes.md').write_text(SOURCE,encoding='utf-8')
    (root/'checklist.md').write_text('# Another document\n\n- [ ] A separate task\n',encoding='utf-8')
    config=m.load_config(root/'mdbm.conf',raw={
        'schema':'mdbm-config/1.0',
        'application':{'root':str(root),'state_directory':str(root/'.mdbm')},
        'appearance':{'theme':'quiet-study','seed':10841,'motion':'off'},
        'capabilities':{'colour_depth':'truecolour'},
    })
    result=m.Workspace(config,restore=False,persist=False)
    result.set_document(m.DocumentModel.loaded(result.files.load('notes.md')))
    result.clock=6.;result.session_seed=10841
    return result


def render(w,width,height,destination):
    w.frame(width,height);w.parse_sync(w.preview_width)
    canvas=w.frame(width,height)
    assert not w.registry.parity_errors(w.hits)
    save_canvas(canvas,destination)
    destination.with_suffix('.txt').write_text(canvas.plain()+'\n',encoding='utf-8')
    return {'file':destination.name,'width':width,'height':height,
            'sha256':hashlib.sha256(destination.read_bytes()).hexdigest(),
            'theme':w.theme.id,'visible_hits':len(w.hits),
            'diagnostics':list(w.parsed.diagnostics) if w.parsed else []}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=m.APP_DIR/'docs'/'screenshots'/'continuation')
    args=parser.parse_args();output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    records=[]
    with tempfile.TemporaryDirectory(prefix='mdbm-continuation-gallery-') as temporary:
        base=Path(temporary)
        w=workspace(base/'review-workspace');w.apply_workspace('review')
        w.open_path('checklist.md');w.activate_document(w.documents[0].id)
        w.doc.move_to(w.doc.text.index('source selection'))
        w.doc.move_to(w.doc.cursor+len('source selection'),True)
        w.status('Review workspace · source selection and reading position stay independent.')
        records.append(render(w,120,40,output/'review-desk.png'))

        w=workspace(base/'copy-workspace')
        w.set_document(m.DocumentModel('# Public guide\n\nA cached remote document remains read only.\n\n'
            '- [x] Read a public document.\n- [ ] Make a local working copy.\n'))
        w.doc.readonly=True
        w._active_state().github=m.GitHubLocation('example','project','main','README.md',False)
        w.apply_workspace('review');w.copy_github_to_local();w.doc.insert('Local revision\n\n')
        records.append(render(w,120,40,output/'editable-local-copy.png'))

        w=workspace(base/'compact-workspace');w.doc.insert('A new unsaved note.\n\n')
        w.request_quit()
        assert w.overlays[-1].title=='Unsaved changes'
        records.append(render(w,40,12,output/'compact-save-guard.png'))
        w.escape()

        w=workspace(base/'budget-workspace');w.apply_workspace('review')
        large=w.files.root/'large-source.md'
        large.write_text('A long delimiter run: '+'*'*700_000,encoding='utf-8')
        w.set_document(m.DocumentModel.loaded(w.files.load(large)))
        w.status('Source remains editable · a preview limit does not discard document text.')
        records.append(render(w,120,40,output/'preview-budget.png'))
        assert w.parsed.diagnostics==('Preview token budget reached; source remains editable.',)
    manifest={'schema':'mdbm-compositor-gallery/1.0',
        'runtime_sha256':hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest(),
        'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'scope':__doc__.strip(),'scenes':records}
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(manifest,indent=2))


if __name__=='__main__':main()

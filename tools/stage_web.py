"""Stage the browser host and exact desktop data without modifying native code."""
import hashlib, json, shutil, subprocess, sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
out=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else root/'dist'/'web'
out.mkdir(parents=True,exist_ok=True)
for p in sorted((root/'web').iterdir()):
    if p.is_file(): shutil.copyfile(p,out/p.name)
files=[root/'mdbm.py',root/'mdbm.conf',*sorted((root/'themes').glob('*.theme')),
       root/'examples'/'tour.md',root/'examples'/'continuation-tour.md']
entries=[]
for src in files:
    data=src.read_bytes()
    relative=src.relative_to(root).as_posix()
    target=out/'runtime'/relative
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(data)
    entries.append({'path':relative,'sha':hashlib.sha1(('blob '+str(len(data))+'\0').encode()+data).hexdigest()})
source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip()
(out/'runtime'/'assets.json').write_text(json.dumps({'source':source,'files':entries},indent=2)+'\n')
print('Staged',len(entries),'exact source/data files at',out)

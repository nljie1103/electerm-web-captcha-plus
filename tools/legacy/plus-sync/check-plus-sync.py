import sys
sys.exit('Archived Electerm Web Plus synchronization tool. It must not be run: '
         'the current runtime sources are authoritative. See tools/legacy/README.md.')
from pathlib import Path
import subprocess,sys,tempfile,shutil
base=Path(__file__).resolve().parent.parent
plus=Path(sys.argv[1]).resolve()
with tempfile.TemporaryDirectory(prefix='plus-sync-') as temp:
    scratch=Path(temp)
    for folder in ['ui','settings']:(scratch/folder).mkdir()
    shutil.copyfile(base/'settings/native-shell.css',scratch/'settings/native-shell.css')
    for name in ['sync-plus-ui.py']:
        subprocess.run([sys.executable,str(base/'scripts'/name),str(plus)],cwd=scratch,check=True)
    subprocess.run(['node',str(base/'scripts/sync-plus-styles.cjs'),str(plus)],cwd=scratch,check=True)
    checked=[]
    for file in scratch.rglob('*'):
        if file.is_file():
            rel=file.relative_to(scratch)
            assert (base/rel).read_bytes()==file.read_bytes(),f'Generated file differs: {rel}'
            checked.append(str(rel))
    for file in (base/'captcha').glob('*.js'):
        if file.name=='types.js':continue # explicit legacy slider compatibility
        upstream=subprocess.check_output(['git','-C',str(plus),'show','HEAD:plus/captcha/'+file.name])
        assert upstream==file.read_bytes(),f'Provider adapter differs: {file.name}'
        checked.append('captcha/'+file.name)
    for name in ['login-guard.js','ip-whitelist.js','credential-status.js']:
        upstream=subprocess.check_output(['git','-C',str(plus),'show','HEAD:plus/security/'+name])
        assert upstream==(base/'settings'/name).read_bytes(),f'Security module differs: {name}'
        checked.append('settings/'+name)
    print(f'Plus baseline: {len(checked)} synchronized files verified')

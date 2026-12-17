"""Full safe-point gate. All browser scripts own temporary data/profile/server fixtures."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
stage=sys.argv[1] if len(sys.argv)>1 else 'current'
if not stage.replace('-','').isalnum():raise SystemExit('Invalid stage label')
folder=ROOT/'.pytest_cache';folder.mkdir(exist_ok=True)
node_dir=ROOT/'.tools/node-v22.23.5-win-x64'
environment={**os.environ,'PYTHONIOENCODING':'utf-8','PATH':str(node_dir)+os.pathsep+os.environ.get('PATH','')}
results={}

def run(name,command):
    path=folder/f'design-{stage}-{name}.log'
    with path.open('w',encoding='utf8') as log:
        process=subprocess.run(command,cwd=ROOT,env=environment,stdout=log,stderr=subprocess.STDOUT)
    print(name+': '+('PASS' if process.returncode==0 else 'FAIL'),flush=True)
    if process.returncode:print('\n'.join(path.read_text(encoding='utf8',errors='replace').splitlines()[-14:]),flush=True)
    return name,{'exit_code':process.returncode,'log':str(path.relative_to(ROOT))}

commands=[('pytest',[sys.executable,'-m','pytest','tests','-q'])]
web=None
for path in sorted((ROOT/'tests').glob('check_*_browser.py')):
    item=(path.stem,[sys.executable,str(path)])
    if path.stem=='check_web_import_browser':web=item
    else:commands.append(item)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    futures=[pool.submit(run,*item) for item in commands]
    for future in concurrent.futures.as_completed(futures):
        name,result=future.result();results[name]=result
if web:
    name,result=run(*web);results[name]=result
for script in ('typecheck','build'):
    name,result=run(script,[str(node_dir/'node.exe'),str(node_dir/'node_modules/npm/bin/npm-cli.js'),'--prefix','ui','run',script]);results[name]=result
(folder/f'design-{stage}-results.json').write_text(json.dumps(results,indent=2),encoding='utf8')
raise SystemExit(1 if any(value['exit_code'] for value in results.values()) else 0)

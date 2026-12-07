"""Check distribution inventory, bundle, catalog, and checksums without game files."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from patch import installer as p


def records(raw):
    if raw[:4]!=b'FORM' or raw[8:12]!=b'LANG' or int.from_bytes(raw[4:8],'big')!=len(raw)-8:
        raise ValueError('Invalid IFF header')
    i=12;english=None
    while i<len(raw):
        if i+8>len(raw):raise ValueError('Truncated chunk')
        tag=raw[i:i+4];n=int.from_bytes(raw[i+4:i+8],'big');i+=8
        if i+n+(n&1)>len(raw):raise ValueError('Truncated IFF payload')
        if tag==b'ENGL':
            if english is not None:raise ValueError('Duplicate ENGL chunk')
            english=raw[i:i+n]
        i+=n+(n&1)
    if english is None:raise ValueError('Missing ENGL chunk')
    i=0
    while i<len(english):
        if i+5>len(english):raise ValueError('Truncated caption')
        frame,n=struct.unpack_from('<IB',english,i);i+=5
        if n<1 or i+n>len(english) or english[i+n-1]!=0:raise ValueError('Invalid caption')
        yield frame,english[i:i+n-1];i+=n


def main():
    arg=argparse.ArgumentParser();arg.add_argument('--write-checksums',action='store_true');a=arg.parse_args()
    doc=p.metadata();bundle=p.bundle(doc)
    if set(bundle)!={q.relative_to(ROOT).as_posix() for q in (ROOT/'FLICS').iterdir()}:raise ValueError('IFF inventory mismatch')
    with (ROOT/'data/translations.csv').open(encoding='utf-8',newline='') as f:rows=list(csv.DictReader(f))
    byid={r['id']:r for r in rows};slots=json.loads((ROOT/'data/usecode_slots.json').read_text())
    if len(rows)!=1392 or len(byid)!=1392 or len(slots)!=588 or set(slots)!={r['id'] for r in rows if r['category']!='FMV'}:raise ValueError('Catalog inventory mismatch')
    codes=json.loads((ROOT/'data/fmv_codebook.json').read_text(encoding='utf-8'));seen=0
    for name,raw in bundle.items():
        for i,(frame,caption) in enumerate(records(raw)):
            r=byid[f'{Path(name).name}:{i}']
            if int(r['frame'])!=frame or b''.join(bytes.fromhex(codes[c]) for c in r['current'])!=caption:raise ValueError('FMV catalog mismatch')
            seen+=1
    if seen!=804:raise ValueError('FMV record count mismatch')
    forbidden={'.exe','.flx','.avi','.ttf','.otf','.iso','.zip','.7z','.sav','.dat','.bmp','.dll','.com'}
    sums=ROOT/'SHA256SUMS.txt';files=[]
    for q in ROOT.rglob('*'):
        rel=q.relative_to(ROOT)
        if set(rel.parts)&{'.git','__pycache__','.venv','venv','.pytest_cache'}:continue
        if q.is_symlink():raise ValueError('Link in distribution: '+str(rel))
        if not q.is_file() or q==sums or q.suffix in ('.pyc','.pyo'):continue
        if q.suffix.lower() in forbidden or any(s.startswith('_NO_REGRET_KO_') and s.endswith('BACKUP') for s in rel.parts):raise ValueError('Unwanted resource: '+str(rel))
        if q.suffix.lower()=='.iff' and rel.as_posix() not in bundle:raise ValueError('Unwanted IFF')
        files.append(q)
    expected=''.join(f'{hashlib.sha256(q.read_bytes()).hexdigest()}  {q.relative_to(ROOT).as_posix()}\n' for q in sorted(files,key=lambda q:q.relative_to(ROOT).as_posix())).encode()
    if a.write_checksums:sums.write_bytes(expected)
    elif sums.read_bytes()!=expected:raise ValueError('Distribution checksum mismatch')
    print(f'PASS: {len(files)} checksums, 75 resource specs, 72 IFF, 804 exact caption records, 1392 catalog rows')

if __name__=='__main__':main()

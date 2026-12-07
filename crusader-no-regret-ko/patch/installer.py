"""Stock-only installer with hash validation, exact backup and recovery."""
from pathlib import Path
import hashlib
import json
import os
import re
import shutil
import stat
import tempfile

from .delta import apply_delta, fingerprint

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT/'data'/'patch.json'
BACKUP = '_NO_REGRET_KO_BACKUP'
CORE = ('REGRET.EXE', 'STATIC/FONTS.FLX', 'USECODE/EUSECODE.FLX')


class PatchError(Exception):
    pass


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def safe_path(root, name):
    node = root
    for part in name.split('/'):
        if not part or part in ('.', '..') or ':' in part or '\\' in part:
            raise PatchError('Invalid resource path')
        node = node/part
        try:
            info = node.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise PatchError('Linked resource path: '+str(node))
    return node


def read(root, name):
    p = safe_path(root, name)
    if not p.exists():
        return None
    if not p.is_file():
        raise PatchError('Expected regular file: '+name)
    return p.read_bytes()


def metadata():
    doc = json.loads(MANIFEST.read_text(encoding='utf-8'))
    names = set(doc['stock'])
    iff = names-set(CORE)
    if (doc['format'] != 'NOREGRET_STOCK_ONLY_V1' or len(iff)!=72 or len(names)!=75
            or any(not re.fullmatch(r'FLICS/[A-Z0-9]{1,8}\.IFF', n) for n in iff)
            or set(doc['target'])!=names or set(doc['delta'])!=set(CORE)):
        raise PatchError('Invalid release inventory')
    for specs in (doc['stock'], doc['target']):
        for spec in specs.values():
            if (set(spec)!= {'size','sha256'} or type(spec['size']) is not int or spec['size']<=0
                    or not re.fullmatch(r'[0-9a-f]{64}',spec['sha256'])):
                raise PatchError('Invalid resource fingerprint')
    return doc


def bundle(doc):
    result = {}
    for n in sorted(set(doc['target'])-set(CORE)):
        data = read(ROOT,n)
        if data is None or fingerprint(data)!=doc['target'][n]:
            raise PatchError('Bundled IFF missing or damaged: '+n)
        result[n]=data
    return result


def snapshot(game, doc):
    return {n:read(game,n) for n in doc['stock']}


def matches(data, spec):
    return data is not None and fingerprint(data)==spec


def stock_snapshot(game, doc):
    if not game.is_dir():
        raise PatchError('게임 폴더가 없습니다.')
    if any(p.name.upper().startswith('_NO_REGRET_KO_') and p.name.upper().endswith('BACKUP') for p in game.iterdir()):
        raise PatchError('기존 패치 백업이 있습니다. 기존 패치를 제거한 순정 게임을 지정하십시오.')
    old = snapshot(game,doc)
    for n,data in old.items():
        if data is None and n not in CORE:
            continue
        if not matches(data,doc['stock'][n]):
            raise PatchError('순정 파일이 아니거나 누락되었습니다: '+n)
    return old


def targets(doc, old):
    out = bundle(doc)
    for n in CORE:
        out[n]=apply_delta(old[n],doc['delta'][n],doc['target'][n])
    return out


def read_backup(game, doc):
    folder=safe_path(game,BACKUP)
    if not folder.is_dir():
        raise PatchError('Backup directory missing')
    raw=read(folder,'manifest.json')
    if raw is None:
        raise PatchError('Backup ledger missing')
    ledger=json.loads(raw)
    absent=ledger.get('absent')
    if (set(ledger)!= {'format','manifest_sha256','absent'} or ledger['format']!='NOREGRET_STOCK_BACKUP_V1'
            or ledger['manifest_sha256']!=sha(MANIFEST.read_bytes()) or type(absent) is not list
            or any(type(n) is not str for n in absent) or len(set(absent))!=len(absent)
            or not set(absent)<=set(doc['stock'])-set(CORE)):
        raise PatchError('Invalid backup ledger')
    old={}
    for n in doc['stock']:
        data=read(folder,'original/'+n)
        if n in absent:
            if data is not None:
                raise PatchError('Unexpected original backup: '+n)
        elif not matches(data,doc['stock'][n]):
            raise PatchError('Original backup missing or damaged: '+n)
        old[n]=data
    return old


def recovery(game, doc):
    old=read_backup(game,doc)
    current=snapshot(game,doc)
    complete=True
    for n,data in current.items():
        ok=matches(data,doc['target'][n])
        if not ok and data!=old[n]:
            raise PatchError('알 수 없는 파일 변경: '+n)
        complete=complete and ok
    return old,current,complete


def status(game):
    try:
        game=Path(game).expanduser().resolve();doc=metadata()
        if safe_path(game,BACKUP).exists():
            return 'APPLIED' if recovery(game,doc)[2] else 'RECOVERABLE'
        targets(doc,stock_snapshot(game,doc))
        return 'STOCK_READY'
    except Exception as e:
        return 'NOT_READY: '+str(e)


def verify(game):
    game=Path(game).expanduser().resolve();doc=metadata()
    if not recovery(game,doc)[2]:
        raise PatchError('설치가 완전하지 않습니다. 순정 상태로 복원하십시오.')
    return {'state':'APPLIED','verified_resources':75,'bundled_iff':72}


def _write_atomic(p, raw):
    p.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(prefix='.noregret_',suffix='.tmp',dir=p.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def _write_backup(p,raw):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('xb') as f:
        f.write(raw);f.flush();os.fsync(f.fileno())


def _replace(game, values):
    for n,data in values.items():
        p=safe_path(game,n)
        if read(game,n)==data:
            continue
        if data is None:
            p.unlink()
        else:
            _write_atomic(p,data)
    if any(read(game,n)!=data for n,data in values.items()):
        raise PatchError('Post-write verification failed')


def apply(game):
    game=Path(game).expanduser().resolve();doc=metadata();folder=safe_path(game,BACKUP)
    if folder.exists():
        verify(game);return '이미 적용된 패치입니다.'
    old=stock_snapshot(game,doc);new=targets(doc,old)
    stage=Path(tempfile.mkdtemp(prefix='.noregret_stage_',dir=game));committed=False
    try:
        for n,data in old.items():
            if data is not None:
                _write_backup(stage/'original'/n,data)
        ledger={'format':'NOREGRET_STOCK_BACKUP_V1','manifest_sha256':sha(MANIFEST.read_bytes()),'absent':[n for n,data in old.items() if data is None]}
        _write_backup(stage/'manifest.json',(json.dumps(ledger,indent=2)+'\n').encode('utf-8'))
        if folder.exists() or snapshot(game,doc)!=old:
            raise PatchError('Game files changed during preparation')
        stage.rename(folder);committed=True
        if read_backup(game,doc)!=old:
            raise PatchError('Backup verification failed')
        _replace(game,new);verify(game)
        return '한국어 패치 설치 완료'
    except BaseException:
        if committed:
            try:
                recovery(game,doc);_replace(game,old);shutil.rmtree(folder)
            except BaseException as e:
                raise PatchError('설치 및 자동 복원 실패. 백업을 보존했습니다: '+str(e)) from e
        raise
    finally:
        if stage.exists():shutil.rmtree(stage)


def restore(game):
    game=Path(game).expanduser().resolve();doc=metadata()
    old,current,_=recovery(game,doc)
    try:
        _replace(game,old)
    except BaseException:
        try:
            recovery(game,doc);_replace(game,current)
        except BaseException as e:
            raise PatchError('복원 및 롤백 실패. 백업을 보존했습니다: '+str(e)) from e
        raise
    shutil.rmtree(safe_path(game,BACKUP))
    return '순정 게임 파일 복원 완료'

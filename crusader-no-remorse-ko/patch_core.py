from __future__ import annotations
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys, tempfile, time, zipfile
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
TOOLS = BASE_DIR / 'tools'
sys.path.insert(0, str(TOOLS))
from shape_tools import read_flx, write_flx, decode_shape, encode_shape, TRANSPARENT
from png_indexed import quantize_to_palette
from runtime_patch import (build_charset, audit_catalogs, audit_item_pickup_layout, patch_exe_renderer,
                           patch_exe_strings, patch_usecode, patch_fonts, encode_text)
from catalog_io import load_catalog

VERSION='0.10.78'
BACKUP_DIR='_CRUSADER_KO_BACKUP_v0.10.78'
MANIFEST='crusader_ko_backup_manifest.json'
SUPPORTED={
 'CRUSADER.EXE':'dd0e9eea3547ee0c61a7f016a19978a4222ac37ba2def169c2a216d4231acbe3',
 'USECODE/EUSECODE.FLX':'1e1bb254c921d9d34189baa50e93f931e593242419fc968bcbea154857bf43c3',
 'STATIC/GUMPS.FLX':'81561d76f6531e77bb4a2dfbf9ed05b4d679f5ba0bd67c7859806a4bc50c558c',
 'STATIC/FONTS.FLX':'68e9f062b2e1ff103cd3d5dbf8d6db9eee48aa58e3f61391dff044492251665e',
}

# Profiles describe exact file sets, never independent per-file whitelists.
DIGITAL_SUPPORTED = dict(SUPPORTED, **{
 'CRUSADER.EXE':'60dfc1b3deac042e9a177b60a612f3a76828f6206995bcc4740cc7b35ab15636',
 'STATIC/FONTS.FLX':'db811c7d7f538f4a264223267c0b9777ef46a6f27ed38a2e06248175e66883e3',
})
STOCK_PROFILES={'cd_v123':SUPPORTED,'digital_145':DIGITAL_SUPPORTED}
PROFILE_LABELS={'cd_v123':'CD v1.23','digital_145':'디지털판 (NE 145 / 첨부판)'}
DIGITAL_DISTRIBUTION_MANIFEST=BASE_DIR/'assets'/'patched_output_digital_manifest.json'

def _stock_profile(hashes):
 return next((name for name,expected in STOCK_PROFILES.items() if hashes==expected),None)

def _backup_profile(bdir):
 return _stock_profile({rel:sha256(bdir/rel) if (bdir/rel).is_file() else None for rel in SUPPORTED})

# Deterministic game files that may be exported for copy-only distribution.
# CRUSADER.CFG is intentionally excluded because it can contain per-user audio,
# CD path, input and other machine-specific settings. Backups/saves are never
# exported. The FLICS list is resolved from the bundled patched-output manifest.
DISTRIBUTION_MANIFEST = BASE_DIR / 'assets' / 'patched_output_manifest.json'
DISTRIBUTION_DEFAULT_NAME = 'Crusader_No_Remorse_KO_v0.10.78_PATCHED_FILES.zip'

# Menu/GUMP localization is image-only in v0.10.61 and later.
# Only PNG frames listed in assets/user_gumps_manifest.json are replaced.
# The manifest is the authoritative menu visual target set; no CSV menu rendering is used.

class PatchError(RuntimeError): pass

def sha256(path: Path)->str:
 h=hashlib.sha256()
 with path.open('rb') as f:
  for c in iter(lambda:f.read(1<<20),b''): h.update(c)
 return h.hexdigest()

def _distribution_core_hashes(profile='cd_v123')->dict[str,str]:
 """Return deterministic hashes for one exact edition."""
 try:
  m=_load_distribution_manifest(profile)
  return {rel:str(m['files'][rel]['sha256']) for rel in SUPPORTED}
 except Exception:
  return {}

def classify_install_core(root:Path)->dict:
 root=Path(root); per={}
 for rel in SUPPORTED:
  q=root/rel
  got=sha256(q) if q.is_file() else None
  per[rel]={'state':'missing' if got is None else 'unknown','sha256':got,'size':q.stat().st_size if got is not None else None}
 hashes={rel:info['sha256'] for rel,info in per.items()}
 profile=_stock_profile(hashes)
 if profile: overall='stock'
 else:
  profile=next((name for name in STOCK_PROFILES if hashes==_distribution_core_hashes(name)),None)
  overall='patched' if profile else 'unknown'
 if profile:
  for info in per.values(): info['state']=overall
 else:
  for rel,info in per.items():
   if info['sha256'] is None: continue
   if any(info['sha256']==p[rel] for p in STOCK_PROFILES.values()): info['state']='stock'
   elif any(info['sha256']==_distribution_core_hashes(name).get(rel) for name in STOCK_PROFILES): info['state']='patched'
  states={v['state'] for v in per.values()}
  if 'missing' in states: overall='missing'
  elif states<={'stock','patched'}: overall='mixed'
 return {'overall':overall,'profile':profile,'files':per}

def _core_state_error(root:Path)->PatchError:
 c=classify_install_core(root); overall=c['overall']; lines=[]
 labels={'stock':'순정','patched':f'v{VERSION} 패치 결과','unknown':'알 수 없는 파일','missing':'누락'}
 for rel in SUPPORTED:
  v=c['files'][rel]; got=v['sha256'] or '-'
  lines.append(f"{rel}: {labels[v['state']]} / size={v['size']} / sha256={got}")
 if overall=='patched':
  return PatchError(
   f'이 게임 폴더에는 이미 v{VERSION} 배포용 패치 파일이 적용되어 있습니다. '
   'PATCHED_FILES.zip을 순정 게임에 덮어쓴 경우에는 한국어 패치 적용을 다시 실행할 필요가 없습니다. '
   '원본 백업 폴더가 없는 copy-only 설치에서는 원본 복원/재패치를 할 수 없으므로, 재패치가 필요하면 순정 게임 파일에서 다시 시작하세요.\n' + '\n'.join(lines))
 if overall=='mixed':
  return PatchError('순정/패치 파일 또는 서로 다른 판본의 파일이 섞여 있습니다. 순정 세트를 다시 준비하거나 배포용 ZIP 전체를 한 번에 적용하세요.\n'+'\n'.join(lines))
 if overall=='missing':
  return PatchError('필수 게임 파일이 누락되어 있습니다.\n'+'\n'.join(lines))
 return PatchError('지원 대상 원본과 실제 파일이 다릅니다. 아래 파일별 상태를 확인하세요.\n'+'\n'.join(lines))


def verify_game(root: Path, allow_patched=False)->dict:
 root=Path(root)
 c=classify_install_core(root)
 missing=[rel for rel,v in c['files'].items() if v['state']=='missing']
 if missing: raise _core_state_error(root)
 state={rel:c['files'][rel]['sha256'] for rel in SUPPORTED}
 backup=root/BACKUP_DIR/MANIFEST
 if allow_patched and backup.is_file():
  # A valid pristine recovery backup is necessary but NOT sufficient to mark
  # an arbitrary live executable as verified. Check live state and all 139
  # patched outputs too; a modified live core must fail even with good backup.
  try:
   m=json.loads(backup.read_text(encoding='utf-8'))
   _preflight_restore(root,backup.parent,m)
  except PatchError: raise
  except Exception as e:
   raise PatchError(f'패치 백업 manifest 검증 실패: {e}') from e
  if c['overall']=='stock':
   return state
  if c['overall']=='patched':
   verify_patched_distribution_files(root)
   return state
  raise _core_state_error(root)
 if c['overall']=='stock':
  return state
 if allow_patched and c['overall']=='patched':
  # Copy-only distribution installs do not have a backup manifest.  Validate
  # the complete 139-file patched result instead of misreporting it as an
  # unsupported original.
  verify_patched_distribution_files(root)
  return state
 raise _core_state_error(root)

def _recover_previous_patch(root:Path, log=print)->bool:
    """Recover pristine supported files from an older v0.10.x backup.

    Test builds previously required a manual restore before applying a newer
    version.  If the selected game is already patched, look for an older
    _CRUSADER_KO_BACKUP_v*_TEST directory whose backed-up supported files
    match one exact supported pristine profile. Restore only those known originals plus
    files/directories recorded as patch-created.  Saves and unrelated game
    files are never touched.
    """
    root=Path(root)
    cands=[]
    for bdir in root.glob('_CRUSADER_KO_BACKUP_v*'):
        mf=bdir/MANIFEST
        if not mf.is_file():
            continue
        try:
            m=json.loads(mf.read_text(encoding='utf-8'))
        except Exception:
            continue
        profile=_backup_profile(bdir)
        ok=profile is not None
        live=classify_install_core(root)
        if live['profile'] and live['profile']!=profile:
            ok=False
        if ok:
            # Never use a CD backup to convert a digital installation, or vice
            # versa, even when only one of the distinguishing files is known.
            for other in STOCK_PROFILES:
                if other==profile: continue
                for rel in ('CRUSADER.EXE','STATIC/FONTS.FLX'):
                    got=live['files'][rel]['sha256']
                    if got in (STOCK_PROFILES[other][rel],_distribution_core_hashes(other).get(rel)) and got is not None:
                        ok=False
        # A candidate backup is only trusted if *every* file recorded in its
        # manifest still matches the recorded hash/size. This includes CFG or
        # pre-existing local FLICS files, not just the four supported cores.
        if ok:
            for rel,info in m.get('files',{}).items():
                src=bdir/rel
                try:
                    expected_hash=str(info['sha256'])
                    expected_size=int(info.get('size',src.stat().st_size))
                except Exception:
                    ok=False; break
                if (not src.is_file() or src.stat().st_size!=expected_size or
                        sha256(src)!=expected_hash):
                    ok=False; break
        if ok:
            try: _preflight_restore(root,bdir,m)
            except PatchError: ok=False
        if ok:
            cands.append((bdir.stat().st_mtime,bdir,m))
    if not cands:
        return False
    _,bdir,m=max(cands,key=lambda x:x[0])
    log(f'이전 TEST 패치 감지: {bdir.name}의 검증된 순정 백업으로 자동 복구 후 업그레이드합니다.')
    for rel in SUPPORTED:
        src=bdir/rel; dst=root/rel
        dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst)
    # Restore optional files that the older patch explicitly backed up.
    for rel,info in m.get('files',{}).items():
        if rel in SUPPORTED: continue
        src=bdir/rel
        if src.is_file():
            dst=root/rel; dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst)
    for rel in m.get('created_files',[]):
        q=root/rel
        if q.is_file(): q.unlink()
    for rel in sorted(m.get('created_dirs',[]),key=len,reverse=True):
        q=root/rel
        try:
            if q.is_dir() and not any(q.iterdir()): q.rmdir()
        except OSError:
            pass
    verify_game(root)
    return True


def _backup(root:Path, rels:list[str], created_candidates:list[str]|None=None)->Path:
 bdir=root/BACKUP_DIR; bdir.mkdir(exist_ok=True)
 profile=classify_install_core(root)['profile']
 if not profile: raise PatchError('순정 판본 확인 실패')
 manifest={'version':VERSION,'profile':profile,'created':time.strftime('%Y-%m-%d %H:%M:%S'),'files':{},'created_files':[],'created_dirs':[]}
 seen=set()
 for rel in rels:
  rel=str(rel).replace('\\','/').lstrip('/')
  if rel in seen: continue
  seen.add(rel); src=root/rel
  if not src.is_file(): continue
  dst=bdir/rel; dst.parent.mkdir(parents=True,exist_ok=True)
  if dst.exists():
   # Never bless a stale/tampered same-version backup by rewriting only its
   # manifest.  Reapply is safe only when the existing backup is byte-for-byte
   # the file currently about to be patched/restored.
   if dst.stat().st_size!=src.stat().st_size or sha256(dst)!=sha256(src):
    raise PatchError(f'기존 백업이 현재 원본과 일치하지 않습니다: {rel} ({bdir.name})')
  else:
   shutil.copy2(src,dst)
  manifest['files'][rel]={'sha256':sha256(dst),'size':dst.stat().st_size}
 for rel in created_candidates or []:
  rel=str(rel).replace('\\','/').lstrip('/')
  if not (root/rel).exists(): manifest['created_files'].append(rel)
 # FLICS is created by the patch only when it did not exist before apply.
 if any(r.upper().startswith('FLICS/') for r in (created_candidates or [])) and not (root/'FLICS').exists():
  manifest['created_dirs'].append('FLICS')
 (bdir/MANIFEST).write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
 return bdir

def _preflight_restore(root: Path, bdir: Path, manifest: dict) -> list[str]:
 """Validate ALL backups and cleanup targets before touching a live game file.

 A corrupted late backup must not leave a half-restored installation. Only
 files produced/recorded by this patcher can be replayed or deleted.
 Disk/write failures during the subsequent copy still require a manual retry.
 """
 if not isinstance(manifest, dict) or not isinstance(manifest.get('files'), dict):
  raise PatchError('백업 manifest 파일 목록 형식 오류')
 recorded=manifest['files']
 if not set(SUPPORTED).issubset(recorded):
  raise PatchError('백업 manifest 순정 핵심 파일 목록 누락')
 profile=_stock_profile({rel:recorded[rel].get('sha256') if isinstance(recorded[rel],dict) else None for rel in SUPPORTED})
 if not profile or manifest.get('profile',profile)!=profile:
  raise PatchError('백업 순정 판본 조합 불일치')
 live=classify_install_core(root)
 if live['profile'] and live['profile']!=profile:
  raise PatchError('현재 설치와 원본 백업의 판본 불일치')
 for other in STOCK_PROFILES:
  if other==profile: continue
  for rel in ('CRUSADER.EXE','STATIC/FONTS.FLX'):
   got=live['files'][rel]['sha256']
   if got is not None and got in (STOCK_PROFILES[other][rel],_distribution_core_hashes(other).get(rel)):
    raise PatchError('현재 설치와 원본 백업의 판본 불일치: '+rel)
 def allowed(rel):
  if not isinstance(rel,str) or not rel or rel.startswith(('/', '\\')) or '\\' in rel:
   return False
  if rel in SUPPORTED or rel=='CRUSADER.CFG': return True
  parts=rel.split('/')
  return len(parts)==2 and parts[0]=='FLICS' and parts[1].upper().endswith('.TXT') and parts[1] not in ('.','..') and '..' not in parts
 for rel,meta in recorded.items():
  if not allowed(rel) or not isinstance(meta,dict):
   raise PatchError(f'백업 manifest 허용되지 않은 경로/항목: {rel}')
  src=bdir/rel
  if not src.resolve().is_relative_to(bdir.resolve()) or not (root/rel).resolve().is_relative_to(root.resolve()):
   raise PatchError(f'백업 또는 게임 경로가 허용된 폴더 밖으로 연결됩니다: {rel}')
  try:
   size=int(meta['size']); expected=str(meta['sha256'])
  except (ValueError,TypeError,KeyError) as e:
   raise PatchError(f'백업 manifest 해시/크기 오류: {rel}') from e
  if size<0 or len(expected)!=64 or not src.is_file() or src.stat().st_size!=size or sha256(src)!=expected:
   raise PatchError(f'백업 파일 무결성 오류: {rel}')
  if rel in SUPPORTED and expected!=STOCK_PROFILES[profile][rel]:
   raise PatchError(f'백업 순정 해시 불일치: {rel}')
 for name, directory in (('created_files',False),('created_dirs',True)):
  values=manifest.get(name,[])
  if not isinstance(values,list): raise PatchError(f'백업 manifest {name} 형식 오류')
  for rel in values:
   if not isinstance(rel,str) or (rel!='FLICS' if directory else not allowed(rel)):
    raise PatchError(f'백업 manifest 삭제 대상 경로 오류: {rel}')
   if not (root/rel).resolve().is_relative_to(root.resolve()):
    raise PatchError(f'백업 manifest 삭제 대상 폴더 밖 경로: {rel}')
   if not directory and rel in recorded:
    raise PatchError(f'백업 manifest에 복원/삭제 대상 중복: {rel}')
 return list(recorded)


def restore(root:Path, log=print)->None:
 root=Path(root); bdir=root/BACKUP_DIR; mf=bdir/MANIFEST
 if not mf.is_file():
  c=classify_install_core(root)
  if c['overall']=='patched':
   raise PatchError(f'현재 게임은 v{VERSION} 패치 결과이지만 원본 복원 백업이 없습니다. PATCHED_FILES.zip을 직접 덮어쓴 copy-only 설치는 원본 파일을 포함하지 않으므로 패처에서 복원할 수 없습니다. 순정 게임 파일에서 다시 시작하세요.')
  raise PatchError('복원 백업을 찾을 수 없습니다.')
 try:
  m=json.loads(mf.read_text(encoding='utf-8'))
 except (OSError,ValueError) as e:
  raise PatchError(f'백업 manifest 읽기 실패: {e}') from e
 # First validate every input and cleanup path; no game file has changed yet.
 recorded=_preflight_restore(root,bdir,m)
 for rel in recorded:
  src=bdir/rel; dst=root/rel
  dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,dst); log(f'복원: {rel}')
 for rel in m.get('created_files',[]):
  p=root/rel
  if p.is_file():
   p.unlink(); log(f'패치 생성 파일 제거: {rel}')
 for rel in sorted(m.get('created_dirs',[]),key=len,reverse=True):
  p=root/rel
  try:
   if p.is_dir() and not any(p.iterdir()): p.rmdir()
  except OSError: pass
 for rel,exp in STOCK_PROFILES[_backup_profile(bdir)].items():
  if sha256(root/rel)!=exp: raise PatchError(f'복원 후 원본 해시 불일치: {rel}')
 log('복원 및 원본 해시 검증 완료')

def _read_bmp_mask(path:Path)->tuple[int,int,list[int]]:
 b=path.read_bytes()
 if b[:2]!=b'BM': raise PatchError('renderer did not return BMP')
 off=struct.unpack_from('<I',b,10)[0]; dib=struct.unpack_from('<I',b,14)[0]
 w=struct.unpack_from('<i',b,18)[0]; h=struct.unpack_from('<i',b,22)[0]
 planes,bpp=struct.unpack_from('<HH',b,26)
 comp=struct.unpack_from('<I',b,30)[0]
 if planes!=1 or bpp!=24 or comp!=0: raise PatchError('unsupported BMP renderer format')
 topdown=h<0; hh=abs(h); stride=((w*3+3)//4)*4; mask=[0]*(w*hh)
 for y in range(hh):
  sy=y if topdown else hh-1-y
  p=off+sy*stride
  for x in range(w):
   bb,gg,rr=b[p+3*x:p+3*x+3]
   mask[y*w+x]=max(rr,gg,bb)
 return w,hh,mask

_MASK_ASSET_CACHE={}

def _decode_bitmask(hexstr:str, count:int)->list[int]:
 raw=bytes.fromhex(hexstr)
 out=[0]*count
 for i in range(count):
  if raw[i>>3] & (1 << (7-(i&7))): out[i]=255
 return out

def _load_mask_asset(name:str):
 if name in _MASK_ASSET_CACHE: return _MASK_ASSET_CACHE[name]
 p=BASE_DIR/'assets'/name
 if not p.is_file():
  _MASK_ASSET_CACHE[name]=None
  return None
 with gzip.open(p,'rt',encoding='utf-8') as f: data=json.load(f)
 _MASK_ASSET_CACHE[name]=data
 return data

def _fit_rendered_cell(src:list[int], sw:int, sh:int, w:int, h:int)->list[int]:
 pts=[(x,y) for y in range(sh) for x in range(sw) if src[y*sw+x]>=16]
 if not pts: return [0]*(w*h)
 minx=min(x for x,y in pts); maxx=max(x for x,y in pts)
 miny=min(y for x,y in pts); maxy=max(y for x,y in pts)
 bw=maxx-minx+1; bh=maxy-miny+1
 cropx=minx+max(0,(bw-w)//2); cropy=miny+max(0,(bh-h)//2)
 cw=min(w,bw); ch=min(h,bh)
 dx=max(0,(w-cw)//2); dy=max(0,(h-ch)//2)
 out=[0]*(w*h)
 for yy in range(ch):
  for xx in range(cw): out[(dy+yy)*w+dx+xx]=src[(cropy+yy)*sw+cropx+xx]
 return out

def _render_glyph_masks_system(chars:list[str], w:int=10, h:int=10, family='Galmuri7', px=10, mono=True)->dict[str,list[int]]:
 if not chars: return {}
 pad=6; sw=w+pad*2; sh=h+pad*2
 if os.name=='nt':
  cols=32; rows=(len(chars)+cols-1)//cols
  with tempfile.TemporaryDirectory() as td:
   td=Path(td); cp=td/'chars.txt'; bmp=td/'atlas.bmp'
   cp.write_text('\n'.join(chars),encoding='utf-8')
   cmd=['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(TOOLS/'render_atlas.ps1'),
        '-CharsFile',str(cp),'-Family',family,'-PixelSize',str(px),'-CellWidth',str(w),'-CellHeight',str(h),
        '-Columns',str(cols),'-Padding',str(pad),'-Output',str(bmp)]
   if mono: cmd.append('-Monochrome')
   proc=subprocess.run(cmd,text=True,capture_output=True)
   if proc.returncode!=0: raise PatchError('내장 글리프에 없는 문자를 렌더링하지 못했습니다: '+(proc.stderr.strip() or proc.stdout.strip()))
   rw,rh,mask=_read_bmp_mask(bmp)
   if (rw,rh)!=(cols*sw,rows*sh): raise PatchError('font atlas size mismatch')
   out={}
   for i,ch in enumerate(chars):
    cx=(i%cols)*sw; cy=(i//cols)*sh
    src=[mask[(cy+y)*rw+cx+x] for y in range(sh) for x in range(sw)]
    out[ch]=_fit_rendered_cell(src,sw,sh,w,h)
   return out
 try:
  from PIL import Image,ImageDraw,ImageFont
 except Exception as e: raise PatchError('내장 글리프에 없는 문자를 사용하려면 해당 폰트를 설치하거나 Pillow가 필요합니다.') from e
 choices=['/usr/share/fonts/truetype/nanum/NanumSquareR.ttf','/usr/share/fonts/truetype/nanum/NanumGothic.ttf']
 fp=next((q for q in choices if Path(q).is_file()),None)
 if not fp: raise PatchError('내장 글리프에 없는 문자이며 대체 한글 폰트도 찾지 못했습니다.')
 font=ImageFont.truetype(fp,px); out={}
 for ch in chars:
  im=Image.new('L',(sw,sh),0); d=ImageDraw.Draw(im); box=d.textbbox((0,0),ch,font=font)
  tw,th=box[2]-box[0],box[3]-box[1]
  d.text(((sw-tw)//2-box[0],(sh-th)//2-box[1]),ch,font=font,fill=255)
  out[ch]=_fit_rendered_cell(list(im.getdata()),sw,sh,w,h)
 return out

def _render_glyph_masks(chars:list[str], w:int=8, h:int=8, family='Galmuri7', px=8, mono=True)->dict[str,list[int]]:
    """Return a direct-raster font profile bundled with the patch.

    Stock profiles were rendered directly from the user-supplied Galmuri7,
    Galmuri9 and Galmuri11 TTFs at the *requested final pixel size*. No small
    bitmap is scaled up or down at patch time. The TTF files themselves are not
    distributed. Stock apply never falls back to an installed Windows font; if
    an edited catalog introduces a glyph outside the bundled profile, fail with
    an explicit asset-missing error instead of silently substituting a font.
    """
    data=_load_mask_asset('runtime_font_profiles.json.gz')
    key=f'{family}|{int(w)}|{int(h)}|{int(px)}'
    ent=(data or {}).get('profiles',{}).get(key)
    out={}; missing=[]
    if ent:
        table=ent.get('chars',{})
        for ch in chars:
            bits=table.get(ch)
            if bits is None: missing.append(ch)
            else: out[ch]=_decode_bitmask(bits,int(w)*int(h))
    else:
        missing=list(chars)
    if missing:
        # Stock releases must be fully self-contained.  Never silently fall back
        # to a Windows-installed font: that made an otherwise complete build
        # fail on systems without Galmuri7/9/11 installed.  The bundled raster
        # asset is regenerated from the current catalogs before release.
        sample=' '.join(repr(ch) for ch in missing[:12])
        more='' if len(missing)<=12 else f' 외 {len(missing)-12}자'
        raise PatchError(f'패키지 내장 글리프 자산 누락 ({family} {px}px): {sample}{more}. 패치 파일이 손상되었거나 번역 카탈로그가 수정되었습니다.')
    return out

def _load_vga_palette(root:Path,name:str)->list[tuple[int,int,int]]:
 p=Path(root)/'STATIC'/Path(name).name.upper()
 if not p.is_file(): raise PatchError(f'팔레트 파일이 없습니다: STATIC/{p.name}')
 raw=p.read_bytes()
 if len(raw)<768: raise PatchError(f'팔레트 파일이 너무 짧습니다: STATIC/{p.name}')
 return [(raw[i*3]*4,raw[i*3+1]*4,raw[i*3+2]*4) for i in range(256)]


def _quantize_user_gump(path:Path,palette:list[tuple[int,int,int]],ent:dict):
 """Convert one authoritative menu PNG using its manifest policy.

 Quick-save/load question text and YES/NO states deliberately use the same
 small palette-index ramps as the stock GUMPs.  Generic Floyd-Steinberg on
 anti-aliased green text selected many unrelated GAMEPAL indices; those indices
 can change appearance under Crusader's live palette transforms and produced the
 blue/green speckling seen on real hardware.  Constraining those frames to the
 stock ramps removes that instability while preserving the user's glyph shapes.
 """
 allowed=ent.get('stable_indices')
 dither=str(ent.get('dither') or 'auto')
 return quantize_to_palette(path,palette,TRANSPARENT,dither=dither,allowed_indices=allowed)


def _validate_user_gump_assets(root:Path)->list[dict]:
 """Validate the authoritative user-authored PNG asset set before touching GUMPS.FLX."""
 ad=BASE_DIR/'assets'/'user_gumps'; mp=BASE_DIR/'assets'/'user_gumps_manifest.json'
 if not ad.is_dir() or not mp.is_file():
  raise PatchError('사용자 메뉴/GUMP 이미지 자산이 없습니다.')
 try: meta=json.loads(mp.read_text(encoding='utf-8'))
 except Exception as e: raise PatchError(f'사용자 GUMP manifest 읽기 실패: {e}') from e
 items=list(meta.get('items') or [])
 if not items: raise PatchError('사용자 GUMP manifest에 대상 이미지가 없습니다.')
 expected_files={str(e.get('file') or '') for e in items}
 actual_files={q.name for q in ad.glob('*.png') if q.is_file()}
 if actual_files!=expected_files:
  missing=sorted(expected_files-actual_files); extra=sorted(actual_files-expected_files)
  detail=[]
  if missing: detail.append('누락='+', '.join(missing[:8]))
  if extra: detail.append('manifest 외 파일='+', '.join(extra[:8]))
  raise PatchError('사용자 GUMP 자산 집합 불일치: '+('; '.join(detail)))
 seen=set()
 for ent in items:
  fn=str(ent.get('file') or ''); m=re.fullmatch(r'gump_(\d{3})_frame_(\d{3})\.png',fn,re.I)
  if not m: raise PatchError(f'잘못된 사용자 GUMP 파일명: {fn}')
  g,fi=map(int,m.groups()); key=(g,fi)
  if key in seen: raise PatchError(f'중복 사용자 GUMP 프레임: {g}:{fi}')
  seen.add(key)
  if int(ent.get('gump',-1))!=g or int(ent.get('frame',-1))!=fi:
   raise PatchError(f'사용자 GUMP manifest 좌표 불일치: {fn}')
  expected_pal='MISC.PAL' if 58<=g<=72 else 'GAMEPAL.PAL'
  if str(ent.get('palette','')).upper()!=expected_pal:
   raise PatchError(f'사용자 GUMP 팔레트 규칙 불일치: {fn} -> {ent.get("palette")} (expected {expected_pal})')
  stable=ent.get('stable_indices')
  if stable is not None:
   if not isinstance(stable,list) or not stable or any(not isinstance(v,int) or v<0 or v>=255 for v in stable):
    raise PatchError(f'사용자 GUMP stable_indices 오류: {fn}')
   if str(ent.get('dither','none')).lower() not in ('none','off','nearest'):
    raise PatchError(f'안정 팔레트 ramp GUMP는 디더링을 사용할 수 없습니다: {fn}')
  src=ad/fn
  if not src.is_file(): raise PatchError(f'사용자 GUMP 이미지 누락: {fn}')
  if ent.get('sha256') and sha256(src)!=str(ent['sha256']):
   raise PatchError(f'사용자 GUMP 이미지 손상: {fn}')
 return items


def audit_user_gumps_preflight(root:Path)->dict:
 """Validate every user-authored menu PNG before backup or game mutation."""
 root=Path(root); items=_validate_user_gump_assets(root)
 ad=BASE_DIR/'assets'/'user_gumps'; palettes={}; qpixels=0; stable_pixels=0; dither_pixels=0; stable_frames=0; perpal=Counter()
 for ent in items:
  palname=str(ent['palette']).upper()
  if palname not in palettes: palettes[palname]=_load_vga_palette(root,palname)
  fn=ad/str(ent['file'])
  try: w,h,_pix,q=_quantize_user_gump(fn,palettes[palname],ent)
  except Exception as e: raise PatchError(f'{fn.name} GUMP 사전 팔레트 변환 실패: {e}') from e
  if (w,h)!=(int(ent['width']),int(ent['height'])):
   raise PatchError(f'{fn.name}: GUMP 사전검증 크기 불일치: {w}x{h} / manifest {ent["width"]}x{ent["height"]}')
  qpixels+=q; perpal[palname]+=1
  if ent.get('stable_indices') is not None:
   stable_frames+=1; stable_pixels+=q
  else:
   dither_pixels+=q
 return {'frames':len(items),'quantized_pixels':qpixels,'stable_frames':stable_frames,
         'stable_remap_pixels':stable_pixels,'dither_pixels':dither_pixels,'palettes':dict(perpal)}


def audit_live_user_gumps(root:Path)->dict:
    """Prove live GUMPS.FLX contains every manifest-listed PNG frame exactly."""
    root=Path(root); items=_validate_user_gump_assets(root)
    _,objs=read_flx(root/'STATIC/GUMPS.FLX')
    ad=BASE_DIR/'assets'/'user_gumps'; palettes={}; decoded={}; checked=0; mismatches=[]
    for ent in items:
        idx=int(ent['gump']); fi=int(ent['frame']); palname=str(ent['palette']).upper()
        if idx>=len(objs) or not objs[idx]:
            mismatches.append(f'{idx}:{fi}:missing-object'); continue
        if idx not in decoded:
            try: decoded[idx]=decode_shape(objs[idx])[2]
            except Exception as e:
                mismatches.append(f'{idx}:{fi}:decode:{e}'); continue
        frames=decoded[idx]
        if fi>=len(frames) or frames[fi] is None:
            mismatches.append(f'{idx}:{fi}:missing-frame'); continue
        if palname not in palettes: palettes[palname]=_load_vga_palette(root,palname)
        w,h,pix,_=_quantize_user_gump(ad/str(ent['file']),palettes[palname],ent)
        fr=frames[fi]
        if (fr.width,fr.height)!=(w,h):
            mismatches.append(f'{idx}:{fi}:geometry:{fr.width}x{fr.height}!={w}x{h}'); continue
        if bytes(fr.pixels)!=bytes(pix):
            diff=sum(a!=b for a,b in zip(fr.pixels,pix))
            mismatches.append(f'{idx}:{fi}:pixels:{diff}'); continue
        checked+=1
    if mismatches:
        raise PatchError('사용자 메뉴/GUMP 실적용 검증 실패: '+', '.join(mismatches[:12]))
    return {'frames':checked,'objects':len({int(e['gump']) for e in items})}


def patch_gumps(root:Path, log=print):
 """Apply only the user's PNG GUMP artwork, palette-constrained and validated.

 The old CSV/hard-coded menu text renderer is intentionally bypassed.  PNGs are
 treated as the authoritative visual source.  Each frame is converted to the
 palette actually used by that UI family (58..72=MISC.PAL, other bundled frames
 =GAMEPAL.PAL).  Already palette-clean artwork remains visually unchanged;
 out-of-palette RGB is converted with adaptive serpentine Floyd-Steinberg, except quick-save/load text frames which are constrained to stock-safe palette ramps with no diffusion.
 """
 root=Path(root); p=root/'STATIC/GUMPS.FLX'
 items=_validate_user_gump_assets(root)
 hdr,objs=read_flx(p); original=list(objs)
 ad=BASE_DIR/'assets'/'user_gumps'; palettes={}; decoded={}; dirty=set()
 qpixels=0; stable_pixels=0; dither_pixels=0; stable_frames=0; frame_count=0; perpal=Counter()

 for ent in items:
  idx=int(ent['gump']); fi=int(ent['frame']); fn=ad/str(ent['file']); palname=str(ent['palette']).upper()
  if idx>=len(objs) or not objs[idx]: raise PatchError(f'GUMP {idx}가 현재 GUMPS.FLX에 없습니다.')
  if idx not in decoded:
   try: nw,nh,frames=decode_shape(objs[idx])
   except Exception as e: raise PatchError(f'GUMP {idx} decode 실패: {e}') from e
   decoded[idx]=[nw,nh,frames]
  nw,nh,frames=decoded[idx]
  if fi>=len(frames) or frames[fi] is None: raise PatchError(f'GUMP {idx} frame {fi}가 없습니다.')
  fr=frames[fi]
  if palname not in palettes: palettes[palname]=_load_vga_palette(root,palname)
  try: w,h,pix,q=_quantize_user_gump(fn,palettes[palname],ent)
  except Exception as e: raise PatchError(f'{fn.name} 팔레트 변환 실패: {e}') from e
  if (w,h)!=(int(ent['width']),int(ent['height'])):
   raise PatchError(f'{fn.name}: manifest 크기와 PNG 크기가 다릅니다: {w}x{h}')
  if (w,h)!=(fr.width,fr.height):
   raise PatchError(f'{fn.name}: 원본 GUMP 프레임 크기 {fr.width}x{fr.height}와 다릅니다: {w}x{h}')
  fr.pixels[:]=pix; dirty.add(idx); qpixels+=q; frame_count+=1; perpal[palname]+=1
  if ent.get('stable_indices') is not None:
   stable_frames+=1; stable_pixels+=q
  else:
   dither_pixels+=q

 for idx in sorted(dirty):
  nw,nh,frames=decoded[idx]; objs[idx]=encode_shape(nw,nh,frames)

 # Write to a sibling temporary file and fully decode it before replacing the
 # live GUMPS.FLX.  A bad image/encoder result therefore never becomes live.
 tmp=p.with_name('GUMPS.FLX.ko_gump_tmp')
 try:
  write_flx(tmp,hdr,objs)
  th,tobjs=read_flx(tmp)
  if len(tobjs)!=len(original): raise PatchError('GUMPS.FLX 객체 수가 변경되었습니다.')
  for i,(old,newobj) in enumerate(zip(original,tobjs)):
   if i not in dirty:
    if old!=newobj: raise PatchError(f'수정 대상이 아닌 GUMP {i}의 바이트가 변경되었습니다.')
    continue
   onw,onh,ofr=decode_shape(old); nnw,nnh,nfr=decode_shape(newobj)
   if (onw,onh,len(ofr))!=(nnw,nnh,len(nfr)):
    raise PatchError(f'GUMP {i} 구조가 변경되었습니다.')
   for fi,(a,b) in enumerate(zip(ofr,nfr)):
    if (a is None)!=(b is None): raise PatchError(f'GUMP {i} frame {fi} 존재 상태가 변경되었습니다.')
    if a is None: continue
    if (a.width,a.height,a.xoff,a.yoff)!=(b.width,b.height,b.xoff,b.yoff):
     raise PatchError(f'GUMP {i} frame {fi} geometry가 변경되었습니다.')
  os.replace(tmp,p)
 finally:
  if tmp.exists():
   try: tmp.unlink()
   except OSError: pass
 live=audit_live_user_gumps(root)
 log(f"사용자 메뉴/GUMP 실적용 픽셀 검증: {live['frames']}/{len(items)} frames / {live['objects']} objects PASS")
 log(f'사용자 메뉴/GUMP PNG 적용: {frame_count} frames / {len(dirty)} objects')
 log('팔레트: '+', '.join(f'{k} {v}프레임' for k,v in sorted(perpal.items())))
 if stable_frames:
  log(f'GAMEPAL modal/dialog 안정 팔레트: {stable_frames} frames / stock-safe index ramp 고정 / no-dither remap {stable_pixels} pixels')
 if dither_pixels:
  log(f'일반 프레임 팔레트 밖 RGB {dither_pixels} pixel을 adaptive serpentine Floyd-Steinberg로 변환했습니다.')
 elif frame_count-stable_frames:
  log('일반 프레임은 대상 Crusader 팔레트 색상과 일치하여 불필요한 디더링을 생략했습니다.')
 return {'frames':frame_count,'objects':len(dirty),'quantized_pixels':qpixels,
         'stable_frames':stable_frames,'stable_remap_pixels':stable_pixels,
         'dither_pixels':dither_pixels,'palettes':dict(perpal)}

def patch_cfg(root:Path, log=print):
 p=root/'CRUSADER.CFG'
 # Preserve Crusader's unusual CFG byte layout exactly.  The stock file uses
 # LF-CR (0A 0D) separators; decoding and re.sub()-ing whole lines used to drop
 # the CR immediately before "subtitles", changing a user CFG even when it was
 # already enabled.  Replace only the value bytes and leave every surrounding
 # byte untouched.
 raw=p.read_bytes() if p.is_file() else b''
 import re
 m=re.search(br'(?i)(subtitles[ \t]*=[ \t]*)(true|false)', raw)
 if m:
  if m.group(2).lower()==b'true':
   log('CRUSADER.CFG: subtitles=true (byte-preserved)')
   return
  raw=raw[:m.start(2)]+b'true'+raw[m.end(2):]
 else:
  # Minimal installs may not have a CFG.  For an existing file, preserve its
  # existing terminator convention rather than normalizing the entire file.
  if raw and not raw.endswith((b'\n',b'\r')):
   raw+=b'\r\n'
  raw+=b'subtitles=true\r\n'
 p.write_bytes(raw); log('CRUSADER.CFG: subtitles=true')

def _fmv_catalog_entries():
 catp=BASE_DIR/'translations/fmv_ko.csv'
 if not catp.is_file(): return []
 return load_catalog(catp).get('entries',[])

FMV_EXPECTED_TXT_COUNT=135
FMV_EXPECTED_SENTENCES=1004
FMV_EXPECTED_FRAME_MARKERS=1280
FMV_TXT_BUFFER_LIMIT=0x1000
FMV_SUBTITLE_SURFACE_WIDTH=600
FMV_GLYPH_ADVANCE=11

def build_bundled_fmv(mapping:dict[str,bytes])->tuple[dict[str,bytes],dict]:
 """Render Korean TXT directly from bundled timing fragments and catalog IDs.

 No external FLICS directory, English TXT, temporary source folder or
 English substring replacement is needed. Validate everything before apply.
 """
 import base64
 asset=BASE_DIR/'assets/fmv_timeline_templates.json.gz'
 try:
  with gzip.open(asset,'rt',encoding='utf-8') as f: data=json.load(f)
  if data.get('schema')!=1 or not isinstance(data.get('files'),dict):
   raise ValueError('unsupported template schema')
  files=data['files']
  expected={str(rel).split('/')[1] for rel in _load_distribution_manifest()['files'] if str(rel).startswith('FLICS/')}
  if set(files)!=expected or len(files)!=FMV_EXPECTED_TXT_COUNT:
   raise ValueError('template file list mismatch')
  entries={}
  for ent in _fmv_catalog_entries():
   rid=str(ent['id'])
   if rid in entries: raise ValueError(f'duplicate catalog ID: {rid}')
   entries[rid]=ent
  seen=set()
  outputs={}
  for name,parts in sorted(files.items()):
   if not re.fullmatch(r'[A-Z0-9_]{1,8}\.TXT',name) or not isinstance(parts,list) or not parts or len(parts)%2!=1:
    raise ValueError(f'invalid template: {name}')
   raw=bytearray()
   for i,part in enumerate(parts):
    if i%2==0:
     raw.extend(base64.b64decode(part,validate=True))
    else:
     ent=entries[part]
     if part in seen or str(ent['file']).upper()!=name:
      raise ValueError(f'invalid/repeated template ID: {part}')
     seen.add(part)
     ko=str(ent['ko'])
     if not ko or any(c in ko for c in '\r\n\x00'):
      raise ValueError(f'empty or multiline subtitle: {part}')
     if len(ko)*FMV_GLYPH_ADVANCE>FMV_SUBTITLE_SURFACE_WIDTH:
      raise ValueError(f'subtitle exceeds surface width: {part}')
     raw.extend(b'.~'+encode_text(ko,mapping))
   if len(raw)>=FMV_TXT_BUFFER_LIMIT:
    raise ValueError(f'template exceeds stock parser limit: {name}')
   outputs[name]=bytes(raw)
  if seen!=set(entries) or len(seen)!=FMV_EXPECTED_SENTENCES:
   raise ValueError('template/catalog IDs do not match')
 except (OSError,EOFError,ValueError,TypeError,KeyError,AttributeError) as e:
  raise PatchError(f'내장 FMV 타임라인 검증 실패: {e}') from e
 return outputs,_audit_fmv_timeline_data(outputs)

def write_bundled_fmv(outputs:dict[str,bytes],dest:Path,log=print)->None:
 dest=Path(dest)
 dest.mkdir(parents=True,exist_ok=True)
 for name,raw in outputs.items():
  (dest/name).write_bytes(raw)
 log(f'FMV: 내장 타임라인에서 로컬 한국어 TXT {len(outputs)}개 생성: {dest}')

def audit_local_flic_encoding(dest:Path, mapping:dict[str,bytes])->dict:
 """Verify every generated Korean FMV payload uses the same runtime map as object4."""
 dest=Path(dest); checked=0; missing=[]; cache={}
 for ent in _fmv_catalog_entries():
  rel=str(ent.get('file') or '').replace('\\','/').lstrip('/')
  ko=str(ent.get('ko',''))
  if not rel or not ko: continue
  key=rel.upper()
  if key not in cache:
   p=next((q for q in dest.iterdir() if q.is_file() and q.name.upper()==key),None)
   cache[key]=p.read_bytes() if p else b''
  payload=b'.~'+encode_text(ko,mapping)
  if payload not in cache[key]: missing.append(str(ent.get('id') or rel))
  else: checked+=1
 if missing:
  raise PatchError(f'FMV 로컬 DBCS 매핑 검증 실패: {len(missing)}문장 ({", ".join(missing[:12])})')
 return {'checked':checked,'files':len(cache)}

def audit_live_usecode_strings(root:Path)->dict:
 """Assert that every nonempty localized USECODE literal is present at its exact slot.

 The catalog contains the original bytecode offsets, and runtime replacement
 may never change the slot size/opcode/offset. This detects unmodified English
 literals inside all three terminal classes as well as ordinary mission text.
 """
 root=Path(root)
 _,objs=read_flx(root/'USECODE/EUSECODE.FLX')
 _,mapping=build_charset(BASE_DIR)
 cat=load_catalog(BASE_DIR/'translations/usecode_ko.csv')
 checked=0;terminal=Counter(); failures=[]
 for ent in cat['entries']:
  ko=str(ent.get('ko',''))
  if not ko:continue
  cls=int(ent['class']);off=int(ent['offset']);cap=int(ent['max_bytes'])
  d=objs[cls] if cls<len(objs) else b''
  enc=encode_text(ko,mapping)
  if (off+3+cap>=len(d) or d[off]!=0x0d or
      struct.unpack_from('<H',d,off+1)[0]!=cap or
      len(enc)>cap or d[off+3:off+3+cap+1]!=enc+b'\0'*(cap+1-len(enc))):
   failures.append(str(ent.get('id') or f'{cls}:{off}'))
  checked+=1
  if cls in (2585,2591,2593):terminal[cls]+=1
 if failures:
  raise PatchError(f'Computer/USECODE 실적용 검증 실패 {len(failures)}건: '+', '.join(failures[:12]))
 if dict(terminal)!={2585:74,2591:77,2593:106}:
  raise PatchError(f'Computer 문장 전수검사 개수 불일치: {dict(terminal)}')
 return {'slots':checked,'terminal':sum(terminal.values()),'classes':dict(terminal)}


def audit_local_fmv_timeline(dest:Path)->dict:
 """Validate all local TXT movie timelines and custom DBCS encodings.

 This is a format-only safety check, not a simulation of AVI/video/audio
 playback. Existing real-DOS-verified font cache and movie constructor code
 remains untouched.
 """
 dest=Path(dest)
 files={p.name:p.read_bytes() for p in dest.iterdir() if p.is_file() and p.suffix.upper()=='.TXT'} if dest.is_dir() else {}
 return _audit_fmv_timeline_data(files)

def _audit_fmv_timeline_data(files:dict[str,bytes])->dict:
 if len(files)!=FMV_EXPECTED_TXT_COUNT:
  raise PatchError(f'FMV 타임라인: 자막 파일 {len(files)}/{FMV_EXPECTED_TXT_COUNT}')
 frame_total=0; line_total=0; translated=0; max_width=0
 for name,raw in sorted(files.items()):
  if len(raw)>=FMV_TXT_BUFFER_LIMIT:
   raise PatchError(f'FMV 타임라인: 파일 버퍼 상한 초과 {name} ({len(raw)})')
  if b'\x00' in raw:
   raise PatchError(f'FMV 타임라인: NUL 포함 {name}')
  prev=-1
  for n,line in enumerate(raw.splitlines(),start=1):
   if line.startswith(b'@frame'):
    m=re.fullmatch(rb'@frame[ \t]+([0-9]+)[ \t]*',line)
    if m is None:raise PatchError(f'FMV 타임라인: 손상된 @frame {name}:{n}')
    frame=int(m.group(1))
    if frame<prev:raise PatchError(f'FMV 타임라인: 프레임 역전 {name}:{n} ({prev}>{frame})')
    prev=frame;frame_total+=1
    continue
   line_total+=1
   if line.startswith(b'.~'):
    translated+=1
    data=line[2:]; k=0; width=0
    while k<len(data):
     v=data[k]
     if 0x80<=v<=0x85:
      if k+1>=len(data) or data[k+1]<0x80 or (v==0x85 and data[k+1]>0xE3):
       raise PatchError(f'FMV 타임라인: 잘못된 DBCS {name}:{n} +{k}')
      k+=2
     elif v>=0x80:
      raise PatchError(f'FMV 타임라인: 미등록 문자 코드 {name}:{n} +{k}')
     else:k+=1
     width+=FMV_GLYPH_ADVANCE
    max_width=max(max_width,width)
    if width>FMV_SUBTITLE_SURFACE_WIDTH:
     raise PatchError(f'FMV 타임라인: 자막 폭 초과 {name}:{n} ({width}px)')
   elif any(v>=0x80 for v in line):
    raise PatchError(f'FMV 타임라인: .~ 접두어 없는 DBCS {name}:{n}')
 if frame_total!=FMV_EXPECTED_FRAME_MARKERS or translated!=FMV_EXPECTED_SENTENCES:
  raise PatchError(f'FMV 타임라인: @frame={frame_total}/{FMV_EXPECTED_FRAME_MARKERS}, 번역={translated}/{FMV_EXPECTED_SENTENCES}')
 return {'files':len(files),'frames':frame_total,'sentinels':translated,'lines':line_total,'max_width':max_width}


def _post_apply_integrity(root:Path)->dict:
 """Conservative structural validation of the fully patched game image."""
 root=Path(root)
 # EXE must remain a valid DOS MZ + 16-bit NE image.
 exe=(root/'CRUSADER.EXE').read_bytes()
 if len(exe)<0x40 or exe[:2]!=b'MZ': raise PatchError('패치 후 CRUSADER.EXE MZ 헤더 검증 실패')
 neoff=struct.unpack_from('<I',exe,0x3c)[0]
 if neoff+2>len(exe) or exe[neoff:neoff+2]!=b'NE': raise PatchError('패치 후 CRUSADER.EXE NE 헤더 검증 실패')

 # Generic FLX directory parse for USECODE plus full shape decode for the two
 # graphics/font archives most likely to crash immediately if structurally bad.
 _,uobjs=read_flx(root/'USECODE/EUSECODE.FLX')
 if not uobjs: raise PatchError('패치 후 EUSECODE.FLX 객체 디렉터리가 비어 있습니다.')
 audit_live_usecode_strings(root)
 decoded={}
 # GUMPS objects are all SHP structures, so decode every non-empty object.
 rel='STATIC/GUMPS.FLX'; _,gobjs=read_flx(root/rel); gn=0
 for i,obj in enumerate(gobjs):
  if not obj: continue
  try: decode_shape(obj)
  except Exception as e: raise PatchError(f'패치 후 {rel} object {i} decode 실패: {e}') from e
  gn+=1
 if not gn: raise PatchError(f'패치 후 {rel}에 유효한 object가 없습니다.')
 decoded[rel]=gn
 # FONTS.FLX contains heterogeneous legacy objects; only the runtime font
 # objects touched/depended on by this patch use the SHP decoder contract.
 rel='STATIC/FONTS.FLX'; _,fobjs=read_flx(root/rel); fn=0
 for i in (4,6,13,18):
  if i>=len(fobjs) or not fobjs[i]: raise PatchError(f'패치 후 {rel} object {i} 누락')
  try: decode_shape(fobjs[i])
  except Exception as e: raise PatchError(f'패치 후 {rel} object {i} decode 실패: {e}') from e
  fn+=1
 decoded[rel]=fn

 fdir=root/'FLICS'; txt=sorted(q for q in fdir.iterdir() if q.is_file() and q.suffix.upper()=='.TXT') if fdir.is_dir() else []
 if len(txt)!=FMV_EXPECTED_TXT_COUNT: raise PatchError(f'패치 후 로컬 FLICS TXT 수 불일치: {len(txt)} / {FMV_EXPECTED_TXT_COUNT}')
 audit_local_fmv_timeline(fdir)
 over=[q.name for q in txt if q.stat().st_size>=FMV_TXT_BUFFER_LIMIT]
 if over: raise PatchError('패치 후 4096바이트 FMV TXT 버퍼 초과: '+', '.join(over[:12]))
 # No conversion temp file may survive a successful patch.
 if (root/'STATIC/GUMPS.FLX.ko_gump_tmp').exists(): raise PatchError('GUMP 임시 파일이 남아 있습니다.')
 live_gumps=audit_live_user_gumps(root)
 return {'usecode_objects':len(uobjs),'fonts_objects':decoded['STATIC/FONTS.FLX'],
         'gumps_objects':decoded['STATIC/GUMPS.FLX'],'user_gump_frames':live_gumps['frames'],'flics_txt':len(txt)}


def apply(root:Path, log=print):
 root=Path(root)
 if not root.is_dir(): raise PatchError(f'게임 폴더를 찾을 수 없습니다: {root}')
 # Render and validate the bundled subtitles before recovering any prior
 # patch or creating a backup. No external subtitle input is consulted.
 audit=audit_catalogs(BASE_DIR)
 bad=[]
 for name,info in audit.items(): bad.extend(f'{name}:{x}' for x in info['overflow'])
 if bad: raise PatchError('고정 슬롯보다 긴 번역이 있습니다: '+', '.join(bad[:20]))
 chars,mapping=build_charset(BASE_DIR)
 if not chars: raise PatchError('한글 번역 글리프 집합이 비어 있습니다.')
 outputs,fmv_audit=build_bundled_fmv(mapping)
 targets=sorted(outputs)
 log(f"FMV 내장 자막 사전검증: TXT {fmv_audit['files']}/135 / 번역 {fmv_audit['sentinels']}/1004 / @frame {fmv_audit['frames']}/1280 / 최대 TXT {max(map(len,outputs.values()))} bytes / 최대 자막 폭 {fmv_audit['max_width']}px")
 gump_pre=audit_user_gumps_preflight(root)
 log(f"사용자 GUMP 사전검증: {gump_pre['frames']}/{gump_pre['frames']} frames / palette conversion PASS / stable-ramp {gump_pre['stable_frames']} frames ({gump_pre['stable_remap_pixels']} px remap) / adaptive dither 예상 {gump_pre['dither_pixels']} px")
 try:
  verify_game(root)
 except PatchError as original_error:
  if not _recover_previous_patch(root,log):
   # Re-classify after the recovery attempt so a copy-only distribution install
   # is not mislabeled as an unsupported original.
   c=classify_install_core(root)
   if c['overall']!='stock':
    raise _core_state_error(root) from original_error
   raise
 profile=classify_install_core(root)['profile']
 log(f'지원 판본: {PROFILE_LABELS[profile]} ({profile})')
 # Preserve any pre-existing local subtitles for restore; no CD/ISO is accessed.
 local_rels=[f'FLICS/{r}' for r in targets]
 rels=['CRUSADER.EXE','USECODE/EUSECODE.FLX','STATIC/FONTS.FLX','STATIC/GUMPS.FLX','CRUSADER.CFG']
 rels.extend(r for r in local_rels if (root/r).is_file())
 created_candidates=list(local_rels)
 if not (root/'CRUSADER.CFG').exists(): created_candidates.append('CRUSADER.CFG')
 _backup(root,list(dict.fromkeys(rels)),created_candidates=created_candidates)
 try:
  patch_exe_renderer(root/'CRUSADER.EXE')
  n_exe=patch_exe_strings(root/'CRUSADER.EXE',BASE_DIR,mapping)
  n_uc=patch_usecode(root/'USECODE/EUSECODE.FLX',BASE_DIR,mapping)
  terminal_audit=audit_live_usecode_strings(root)
  log(f"Computer/USECODE 전수 적용 확인: {terminal_audit['slots']} 슬롯 / 단말기 {terminal_audit['terminal']}문장 (2585=74,2591=77,2593=106)")
  n_fonts=patch_fonts(root/'STATIC/FONTS.FLX',chars,_render_glyph_masks,log,base_dir=BASE_DIR)
  item_layout=audit_item_pickup_layout(root/'STATIC/FONTS.FLX',BASE_DIR,chars,padding=0x29)
  log(f"아이템 획득 GUMP 검증: name x=66 / padding=41 / 최소 오른쪽 여백 {item_layout['min_right_margin']}px / 최대 폭 {item_layout['max_box']}px")
  patch_gumps(root,log)
  patch_cfg(root,log)
  write_bundled_fmv(outputs,root/'FLICS',log)
  n_fmv,n_fmv_files=fmv_audit['sentinels'],len(outputs)
  fmv_local_audit=audit_local_flic_encoding(root/'FLICS',mapping)
  log(f"FMV 로컬 DBCS 매핑 검증: {fmv_local_audit['checked']}/1004 문장 / object4와 동일 runtime map")
  timeline=audit_local_fmv_timeline(root/'FLICS')
  log(f"FMV 타임라인 검사: @frame {timeline['frames']}/1280 / .~ {timeline['sentinels']}/1004 / 최대 {timeline['max_width']}px")
  integrity=_post_apply_integrity(root)
  log(f"패치 후 구조 검증: NE=PASS / USECODE objects {integrity['usecode_objects']} / FONTS shapes {integrity['fonts_objects']} / GUMPS shapes {integrity['gumps_objects']} / 사용자 GUMP {integrity['user_gump_frames']}/{gump_pre['frames']} pixel-match / FLICS {integrity['flics_txt']}")
 except Exception:
  restore(root,log=lambda *_:None)
  raise
 log(f'DBCS 런타임 훅 적용: 글리프 {len(chars)}자, EXE {n_exe}문장, USECODE {n_uc}문장, 폰트 {n_fonts}개 객체')
 if profile=='digital_145':
  log('FMV: 디지털판 전용 NE/DS 포트 적용 (object4/18 시험 경로 21:3A75/3A94 → 142:3F77/4060); 실제 DOS 재생 미검증.')
 else: log('FMV 안정화(CD판 기준 주소): 실기 PASS한 22:3A75 event object4 cache-MISS 처리와 opening/4060 MonaS10 10x10 구성을 유지합니다. 기존 22:3A75/object4 경로는 변경하지 않습니다. v0.10.73부터의 22:3A94/object18 cache-MISS 시험 훅을 그대로 유지합니다.')
 log('터미널: Galmuri7 8px / object6 7x9·cap-line y=2 유지 / <MORE> redraw 공통 draw(117:0703) DBCS priming 보강 / CAFont 8px advance·9px row pitch 유지')
 log('아이템: 한글 MonaS10 10x10 source -> stock-native 9x9 / ASCII·숫자 원본 frame 보존 / stock 폭 보존 / KEYCARD·CREDITS 포함')
 log(f"폰트 안정성: stock-native scanline reuse 및 전체 프레임 lossless 검사 / FONTS.FLX { (root/'STATIC/FONTS.FLX').stat().st_size } bytes / reachable custom frames NULL entry 0")
 if profile=='cd_v123': log('FMV(CD판 기준 주소): object4=10x10/advance11 + opening object18=10x10/advance11 / 15:026A prefetch 없음 / CRUFMV.LOG I/O 없음 / 22:3A75 event object4 cache MISS 안정화 유지 / 143:4060 constructor 본문·parser 유지, 22:3A94 호출 전 object18만 eviction 시험')
 log(f'FMV 적용 문장: {n_fmv} / 로컬 TXT {n_fmv_files} / 카탈로그 {len(_fmv_catalog_entries())}문장')
 log(f'{VERSION} 적용 완료. 원본은 {BACKUP_DIR} 에 보존됩니다.')


def _load_distribution_manifest(profile='cd_v123')->dict:
 if profile not in STOCK_PROFILES: raise PatchError('지원 판본을 확인할 수 없습니다.')
 p=DIGITAL_DISTRIBUTION_MANIFEST if profile=='digital_145' else DISTRIBUTION_MANIFEST
 if not p.is_file():
  raise PatchError('배포용 패치 결과 manifest가 없습니다. 패치 패키지가 손상되었습니다.')
 try:
  m=json.loads(p.read_text(encoding='utf-8'))
 except Exception as e:
  raise PatchError(f'배포용 manifest 읽기 실패: {e}') from e
 if m.get('profile',profile)!=profile: raise PatchError('배포용 manifest 판본 불일치')
 if str(m.get('version'))!=VERSION:
  raise PatchError(f'배포용 manifest 버전 불일치: {m.get("version")} / {VERSION}')
 files=m.get('files')
 if not isinstance(files,dict) or not files:
  raise PatchError('배포용 manifest에 파일 목록이 없습니다.')
 return m


def verify_patched_distribution_files(root:Path)->dict:
 """Verify the current deterministic patched outputs before redistribution."""
 root=Path(root)
 _post_apply_integrity(root)
 c=classify_install_core(root)
 profile=c['profile']
 if not profile or c['overall']!='patched': raise _core_state_error(root)
 m=_load_distribution_manifest(profile); bad=[]; checked=0
 for rel,info in m['files'].items():
  rel=str(rel).replace('\\','/').lstrip('/')
  p=root/rel
  if not p.is_file():
   bad.append(f'{rel}: missing'); continue
  try:
   size=int(info['size']); exp=str(info['sha256'])
  except Exception:
   raise PatchError(f'배포용 manifest 항목 오류: {rel}')
  got_size=p.stat().st_size; got=sha256(p)
  if got_size!=size or got!=exp:
   bad.append(f'{rel}: hash/size mismatch')
  else: checked+=1
 if bad:
  raise PatchError(f'현재 게임의 패치 결과가 v{VERSION} 배포 기준과 다릅니다: '+', '.join(bad[:12]))
 return {'files':checked,'version':VERSION,'profile':profile}


def export_patched_files(root:Path, output_zip:Path|str|None=None, log=print)->Path:
 """Create a redistribution ZIP containing only verified patched game files.

 CRUSADER.CFG, save data, backup directories, source media and patcher files are
 deliberately excluded. The archive is byte-verified against the bundled
 patched-output manifest both before and after creation.
 """
 root=Path(root)
 if not root.is_dir(): raise PatchError(f'게임 폴더를 찾을 수 없습니다: {root}')
 check=verify_patched_distribution_files(root)
 m=_load_distribution_manifest(check['profile'])
 default=DISTRIBUTION_DEFAULT_NAME.replace('_PATCHED_FILES', '_'+check['profile']+'_PATCHED_FILES')
 out=Path(output_zip) if output_zip is not None else root.parent/default
 if out.suffix.lower()!='.zip': out=out.with_suffix('.zip')
 out=out.expanduser().resolve(); out.parent.mkdir(parents=True,exist_ok=True)
 try:
  out.relative_to(root.resolve())
  raise PatchError('배포 ZIP은 게임 폴더 밖에 저장하세요. 게임 설치 폴더에는 배포용 파일을 남기지 않습니다.')
 except ValueError:
  pass
 tmp=out.with_name(out.name+'.tmp')
 if tmp.exists(): tmp.unlink()
 try:
  with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
   for rel in sorted(m['files'],key=lambda x:x.upper()):
    rel=str(rel).replace('\\','/').lstrip('/')
    src=root/rel
    data=src.read_bytes()
    # Preserve the patched file's real modification time instead of stamping
    # every exported member as 1980-01-01. ZIP's legacy DOS time is local time
    # with 2-second resolution; the Extended Timestamp extra field additionally
    # stores the Unix mtime in whole seconds.
    src_mtime=int(src.stat().st_mtime)
    lt=time.localtime(src_mtime)
    year=min(2107,max(1980,lt.tm_year))
    if year!=lt.tm_year:
     dt=(year,1,1,0,0,0)
    else:
     dt=(lt.tm_year,lt.tm_mon,lt.tm_mday,lt.tm_hour,lt.tm_min,lt.tm_sec)
    zi=zipfile.ZipInfo(rel,date_time=dt)
    zi.compress_type=zipfile.ZIP_DEFLATED
    zi.create_system=3
    zi.external_attr=(0o100644 << 16)
    if 0 <= src_mtime <= 0xffffffff:
     zi.extra=struct.pack('<HHBI',0x5455,5,1,src_mtime)
    z.writestr(zi,data)
  # Verify the actual archive bytes, names, counts and member hashes.
  with zipfile.ZipFile(tmp,'r') as z:
   names=z.namelist()
   expected=[str(x).replace('\\','/').lstrip('/') for x in sorted(m['files'],key=lambda x:x.upper())]
   if names!=expected:
    raise PatchError('배포 ZIP 내부 파일 목록/순서 검증 실패')
   for rel in names:
    data=z.read(rel); info=m['files'][rel]
    if len(data)!=int(info['size']) or hashlib.sha256(data).hexdigest()!=str(info['sha256']):
     raise PatchError(f'배포 ZIP 내부 해시 검증 실패: {rel}')
    # Timestamp QA: prefer the Extended Timestamp mtime when present.  This
    # catches regressions where archive creation silently drops file dates.
    src_mtime=int((root/rel).stat().st_mtime)
    zi=z.getinfo(rel); extra=zi.extra; pos=0; zip_mtime=None
    while pos+4<=len(extra):
     hid,sz=struct.unpack_from('<HH',extra,pos); pos+=4
     body=extra[pos:pos+sz]; pos+=sz
     if hid==0x5455 and len(body)>=5 and (body[0]&1):
      zip_mtime=struct.unpack_from('<I',body,1)[0]; break
    if zip_mtime is not None and zip_mtime!=src_mtime:
     raise PatchError(f'배포 ZIP 수정 시간 검증 실패: {rel}')
    # Legacy DOS timestamp must also represent the same local time to within
    # ZIP's two-second granularity, so Explorer shows a meaningful date.
    lt=time.localtime(src_mtime)
    if 1980<=lt.tm_year<=2107:
     expected=(lt.tm_year,lt.tm_mon,lt.tm_mday,lt.tm_hour,lt.tm_min,lt.tm_sec//2*2)
     got=zi.date_time[:5]+(zi.date_time[5]//2*2,)
     if got!=expected:
      raise PatchError(f'배포 ZIP DOS 수정 시간 검증 실패: {rel}')
  os.replace(tmp,out)
 except Exception:
  try:
   if tmp.exists(): tmp.unlink()
  except OSError: pass
  raise
 side=out.with_suffix(out.suffix+'.sha256')
 side.write_text(f'{sha256(out)}  {out.name}\n',encoding='ascii')
 log(f'배포용 패치 파일 ZIP 생성 완료: {out}')
 log(f"배포 파일: {check['files']}개 / CRUSADER.CFG·SAVEGAME·백업·원본 게임 파일 제외")
 log(f'SHA-256: {sha256(out)}')
 return out


def diagnostic_status(root:Path)->dict:
 root=Path(root)
 core=classify_install_core(root)
 result={'core':core['overall'],'profile':core['profile'],'checks':{},'note':'정적 진단만 수행합니다. 영상/음성/FMV runtime 정지는 실제 DOS 재생이 필요합니다.'}
 for key,func in (
  ('computer',lambda:audit_live_usecode_strings(root)),
  ('fmv',lambda:audit_local_fmv_timeline(root/'FLICS')),
  ('gumps',lambda:audit_live_user_gumps(root)),
 ):
  try:result['checks'][key]={'status':'PASS','result':func()}
  except Exception as e:result['checks'][key]={'status':'FAIL','message':str(e)}
 cfg=root/'CRUSADER.CFG'
 if cfg.is_file():
  raw=cfg.read_bytes()
  m=re.search(rb'(?im)^\s*subtitles\s*=\s*([^\r\n]+)',raw)
  result['subtitles_setting']=(m.group(1).decode('ascii','replace').strip() if m else 'NOT FOUND')
 return result


def status(root:Path)->dict:
 root=Path(root); b=root/BACKUP_DIR/MANIFEST; c=classify_install_core(root)
 return {'root':str(root),'backup':b.is_file(),'state':c['overall'],'profile':c['profile'],'files':c['files'],
         'hashes':{rel:(sha256(root/rel) if (root/rel).is_file() else None) for rel in SUPPORTED}}

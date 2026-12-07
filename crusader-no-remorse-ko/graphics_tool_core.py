from __future__ import annotations
import hashlib,json,re,shutil,time
from collections import Counter
from pathlib import Path
import sys
BASE=Path(__file__).resolve().parent
TOOLS=BASE/'tools';sys.path.insert(0,str(TOOLS))
from shape_tools import read_flx,write_flx,decode_shape,encode_shape,TRANSPARENT
from png_indexed import write_indexed_png,quantize_to_palette

BACKUP_DIR='_CRUSADER_GRAPHICS_BACKUP'
MANIFEST='graphics_manifest.json'
PNG_RE=re.compile(r'^gump_(\d{3})_frame_(\d{3})\.png$',re.I)
PALETTE_FILES=('GAMEPAL.PAL','MISC.PAL','MISC2.PAL','STAR.PAL','DIFF.PAL')
AUTO_MODE='AUTO'

def sha256(p:Path)->str:
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()

def _palette_path(root:Path,name:str)->Path:
    name=Path(str(name)).name.upper()
    if name not in PALETTE_FILES:raise ValueError(f'지원하지 않는 팔레트입니다: {name}')
    return Path(root)/'STATIC'/name

def load_palette(root:Path,name:str)->list[tuple[int,int,int]]:
    p=_palette_path(root,name)
    if not p.is_file():raise ValueError(f'STATIC/{p.name}을 찾을 수 없습니다.')
    b=p.read_bytes()
    if len(b)<768:raise ValueError(f'{p.name}이 너무 짧습니다.')
    # Crusader VGA palette entries are 6-bit channels.
    return [(min(255,b[i*3]*4),min(255,b[i*3+1]*4),min(255,b[i*3+2]*4)) for i in range(256)]

def available_palettes(root:Path)->list[str]:
    return [n for n in PALETTE_FILES if _palette_path(root,n).is_file()]

def normalize_palette_mode(mode:str|None)->str:
    if not mode:return AUTO_MODE
    m=str(mode).strip().upper()
    aliases={'자동':'AUTO','AUTO':'AUTO','GAME':'GAMEPAL.PAL','MENU':'MISC.PAL'}
    m=aliases.get(m,m)
    if m!=AUTO_MODE and m not in PALETTE_FILES:raise ValueError(f'지원하지 않는 팔레트 모드: {mode}')
    return m

def palette_for_gump(mode:str|None,gump:int)->str:
    m=normalize_palette_mode(mode)
    if m!=AUTO_MODE:return m
    # Menu/save-load GUMPs 58..72 are displayed under MISC.PAL, while normal
    # in-game GUMPs use GAMEPAL.PAL.  The user-edited PNG set matches these
    # palettes exactly; using GAMEPAL for 64..72 shifts the red/green UI hues.
    return 'MISC.PAL' if 58<=int(gump)<=72 else 'GAMEPAL.PAL'

def stable_palette_indices_for_gump(gump:int,frame:int):
    """Stock-safe palette ramps for GAMEPAL modal/dialog UI."""
    g=int(gump); f=int(frame)
    if g in (15,16): return list(range(16,32))
    if g in (17,18,21,78,79): return [31,68,69,241]
    if g in (19,20): return [31,242,202] if f==0 else [31,68,69]
    if g==80: return [31,69] if f==0 else [31,68,69]
    return None

def validate_game(root:Path)->Path:
    root=Path(root)
    p=root/'STATIC/GUMPS.FLX'
    if not p.is_file():raise ValueError('STATIC/GUMPS.FLX를 찾을 수 없습니다.')
    return p

def _backup(root:Path)->Path:
    src=validate_game(root);bd=root/BACKUP_DIR;bd.mkdir(exist_ok=True)
    dst=bd/'GUMPS.FLX'
    if not dst.exists():shutil.copy2(src,dst)
    mf=bd/MANIFEST
    if not mf.exists():
        mf.write_text(json.dumps({'created':time.strftime('%Y-%m-%d %H:%M:%S'),'sha256':sha256(dst)},ensure_ascii=False,indent=2),encoding='utf-8')
    return dst

def restore(root:Path,log=print)->None:
    root=Path(root);src=root/BACKUP_DIR/'GUMPS.FLX';mf=root/BACKUP_DIR/MANIFEST
    if not src.is_file():raise ValueError('그래픽 툴 백업을 찾을 수 없습니다.')
    if mf.is_file():
        d=json.loads(mf.read_text(encoding='utf-8'))
        if d.get('sha256') and sha256(src)!=d['sha256']:raise ValueError('그래픽 백업 파일이 손상되었습니다.')
    dst=root/'STATIC/GUMPS.FLX';shutil.copy2(src,dst);log('그래픽 툴 백업 GUMPS.FLX를 복원했습니다.')

def _write_palette_reference(outdir:Path,pal:list[tuple[int,int,int]],name:str)->None:
    sw=8;w=h=16*sw;pix=bytearray(w*h)
    for idx in range(256):
        ox=(idx%16)*sw;oy=(idx//16)*sw
        for y in range(oy,oy+sw):pix[y*w+ox:y*w+ox+sw]=bytes([idx])*sw
    write_indexed_png(outdir/f'{Path(name).stem}_palette.png',w,h,pix,pal,-1)

def _write_all_palette_references(root:Path,outdir:Path,log=print)->list[str]:
    made=[]
    for name in available_palettes(root):
        _write_palette_reference(outdir,load_palette(root,name),name);made.append(name)
    if made:log('팔레트 참조 PNG: '+', '.join(f'{Path(n).stem}_palette.png' for n in made))
    return made

def extract(root:Path,outdir:Path,menu_only:bool=False,palette_mode:str='AUTO',log=print)->dict:
    root=Path(root);p=validate_game(root);outdir=Path(outdir);outdir.mkdir(parents=True,exist_ok=True)
    mode=normalize_palette_mode(palette_mode)
    _write_all_palette_references(root,outdir,log)
    hdr,objs=read_flx(p);items=[];count=0;perpal=Counter();cache={}
    targets=range(58,64) if menu_only else range(len(objs))
    for idx in targets:
        if idx>=len(objs) or not objs[idx]:continue
        try:nw,nh,frames=decode_shape(objs[idx])
        except Exception as e:
            log(f'GUMP {idx}: decode 실패, 건너뜀 ({e})');continue
        palname=palette_for_gump(mode,idx)
        if palname not in cache:cache[palname]=load_palette(root,palname)
        pal=cache[palname]
        for fi,fr in enumerate(frames):
            if fr is None:continue
            fn=f'gump_{idx:03d}_frame_{fi:03d}.png'
            write_indexed_png(outdir/fn,fr.width,fr.height,fr.pixels,pal,TRANSPARENT)
            items.append({'gump':idx,'frame':fi,'file':fn,'width':fr.width,'height':fr.height,
                          'xoff':fr.xoff,'yoff':fr.yoff,'nominal_width':nw,'nominal_height':nh,
                          'palette_file':palname})
            count+=1;perpal[palname]+=1
    manifest={'format':2,'source_gumps_sha256':sha256(p),'menu_only':bool(menu_only),
              'palette_mode':mode,'auto_rule':'GUMP 58-72=MISC.PAL; others=GAMEPAL.PAL',
              'transparent_index':TRANSPARENT,'items':items}
    (outdir/'graphics_workspace.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    parts=', '.join(f'{k} {v}개' for k,v in sorted(perpal.items()))
    log(f'팔레트 적용 indexed PNG {count}개 추출 완료: {outdir} ({parts})')
    return manifest

def apply_workspace(root:Path,outdir:Path,log=print)->dict:
    root=Path(root);p=validate_game(root);outdir=Path(outdir)
    mf=outdir/'graphics_workspace.json'
    if not mf.is_file():raise ValueError('graphics_workspace.json이 없습니다. 먼저 추출하세요.')
    meta=json.loads(mf.read_text(encoding='utf-8'));fmt=int(meta.get('format',1))
    hdr,objs=read_flx(p);changed_objs={};dirty=set();changed_frames=0;quantized=0;cache={};perpal=Counter()
    default_old=str(meta.get('palette','STATIC/GAMEPAL.PAL')).replace('\\','/').split('/')[-1].upper()
    for ent in meta.get('items',[]):
        fn=outdir/str(ent['file'])
        if not fn.is_file():continue
        idx=int(ent['gump']);fi=int(ent['frame'])
        palname=str(ent.get('palette_file') or (default_old if fmt<2 else palette_for_gump(meta.get('palette_mode','AUTO'),idx))).upper()
        if palname not in cache:cache[palname]=load_palette(root,palname)
        pal=cache[palname]
        if idx>=len(objs) or not objs[idx]:raise ValueError(f'GUMP {idx}가 현재 GUMPS.FLX에 없습니다.')
        if idx not in changed_objs:
            nw,nh,frames=decode_shape(objs[idx]);changed_objs[idx]=[nw,nh,frames]
        nw,nh,frames=changed_objs[idx]
        if fi>=len(frames) or frames[fi] is None:raise ValueError(f'GUMP {idx} frame {fi}가 없습니다.')
        fr=frames[fi]
        stable=stable_palette_indices_for_gump(idx,fi)
        w,h,pix,q=quantize_to_palette(fn,pal,TRANSPARENT,dither='none' if stable else 'auto',allowed_indices=stable)
        if (w,h)!=(fr.width,fr.height):
            raise ValueError(f'{fn.name}: 크기가 {w}x{h}입니다. 원본 {fr.width}x{fr.height}를 유지하세요.')
        if pix!=fr.pixels:
            fr.pixels[:]=pix;changed_frames+=1;quantized+=q;dirty.add(idx);perpal[palname]+=1
    if not changed_frames:
        log('변경된 PNG 픽셀이 없습니다. GUMPS.FLX를 수정하지 않았습니다.')
        return {'changed_frames':0,'changed_objects':0,'quantized_pixels':0}
    _backup(root)
    for idx in sorted(dirty):
        nw,nh,frames=changed_objs[idx];objs[idx]=encode_shape(nw,nh,frames)
    tmp=p.with_suffix('.FLX.graphics_tmp')
    write_flx(tmp,hdr,objs)
    _,test=read_flx(tmp)
    for i,obj in enumerate(test):
        if obj:decode_shape(obj)
    shutil.move(str(tmp),str(p))
    log(f'수정 PNG 적용: {changed_frames} frames / {len(dirty)} GUMP objects')
    if perpal:log('적용 팔레트: '+', '.join(f'{k} {v}프레임' for k,v in sorted(perpal.items())))
    if quantized:log(f'선택 팔레트에 없는 RGB {quantized} pixel은 각 프레임의 팔레트에서 가장 가까운 색으로 변환했습니다.')
    return {'changed_frames':changed_frames,'changed_objects':len(dirty),'quantized_pixels':quantized}

def scan_workspace(outdir:Path)->list[Path]:
    outdir=Path(outdir)
    return sorted([p for p in outdir.glob('gump_*_frame_*.png') if PNG_RE.match(p.name)])

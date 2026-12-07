from __future__ import annotations
import struct, zlib
from pathlib import Path

PNG_SIG=b'\x89PNG\r\n\x1a\n'

def _chunk(tag:bytes,data:bytes)->bytes:
    body=tag+data
    return struct.pack('>I',len(data))+body+struct.pack('>I',zlib.crc32(body)&0xffffffff)

def write_indexed_png(path:Path|str,w:int,h:int,pixels:bytes|bytearray,palette:list[tuple[int,int,int]],transparent_index:int=255)->None:
    path=Path(path)
    if len(pixels)!=w*h: raise ValueError('pixel count mismatch')
    pal=list(palette[:256])
    while len(pal)<256: pal.append((0,0,0))
    plte=bytes(c for rgb in pal for c in rgb)
    alpha=bytearray([255]*256)
    if 0<=transparent_index<256: alpha[transparent_index]=0
    raw=bytearray()
    for y in range(h):
        raw.append(0) # filter: None
        raw.extend(pixels[y*w:(y+1)*w])
    out=bytearray(PNG_SIG)
    out+=_chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,3,0,0,0))
    out+=_chunk(b'PLTE',plte)
    out+=_chunk(b'tRNS',bytes(alpha))
    out+=_chunk(b'IDAT',zlib.compress(bytes(raw),9))
    out+=_chunk(b'IEND',b'')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(out)

def _paeth(a:int,b:int,c:int)->int:
    p=a+b-c; pa=abs(p-a); pb=abs(p-b); pc=abs(p-c)
    if pa<=pb and pa<=pc:return a
    if pb<=pc:return b
    return c

def _unfilter(data:bytes,w:int,h:int,bpp:int)->list[bytearray]:
    stride=w*bpp; need=(stride+1)*h
    if len(data)<need: raise ValueError('truncated PNG image data')
    rows=[]; p=0; prev=bytearray(stride)
    for _ in range(h):
        ft=data[p]; p+=1
        cur=bytearray(data[p:p+stride]); p+=stride
        for x in range(stride):
            a=cur[x-bpp] if x>=bpp else 0
            b=prev[x]
            c=prev[x-bpp] if x>=bpp else 0
            if ft==0: pass
            elif ft==1: cur[x]=(cur[x]+a)&255
            elif ft==2: cur[x]=(cur[x]+b)&255
            elif ft==3: cur[x]=(cur[x]+((a+b)//2))&255
            elif ft==4: cur[x]=(cur[x]+_paeth(a,b,c))&255
            else: raise ValueError(f'unsupported PNG filter {ft}')
        rows.append(cur); prev=cur
    return rows

def read_png(path:Path|str):
    """Read a non-interlaced 8-bit PNG.

    Returns ``(width, height, rgba_pixels, indexed_pixels, palette)``.  The
    indexed return is populated only for color type 3, allowing exact palette
    indices to survive round-trips through editors that preserve indexed PNGs.
    """
    b=Path(path).read_bytes()
    if not b.startswith(PNG_SIG): raise ValueError('not a PNG file')
    pos=len(PNG_SIG); ihdr=None; plte=None; trns=None; idat=bytearray()
    while pos+12<=len(b):
        n=struct.unpack_from('>I',b,pos)[0]; tag=b[pos+4:pos+8]; dat=b[pos+8:pos+8+n]
        if pos+12+n>len(b): raise ValueError('truncated PNG chunk')
        if (zlib.crc32(tag+dat)&0xffffffff)!=struct.unpack_from('>I',b,pos+8+n)[0]:
            raise ValueError('PNG CRC mismatch')
        if tag==b'IHDR': ihdr=dat
        elif tag==b'PLTE': plte=dat
        elif tag==b'tRNS': trns=dat
        elif tag==b'IDAT': idat.extend(dat)
        elif tag==b'IEND': break
        pos+=12+n
    if ihdr is None: raise ValueError('PNG has no IHDR')
    w,h,depth,ctype,comp,flt,interlace=struct.unpack('>IIBBBBB',ihdr)
    if depth!=8 or comp!=0 or flt!=0 or interlace!=0:
        raise ValueError('only non-interlaced 8-bit PNG is supported')
    bpp={0:1,2:3,3:1,4:2,6:4}.get(ctype)
    if bpp is None: raise ValueError(f'unsupported PNG color type {ctype}')
    rows=_unfilter(zlib.decompress(bytes(idat)),w,h,bpp)
    pal=[]
    if plte:
        if len(plte)%3: raise ValueError('bad PLTE')
        pal=[tuple(plte[i:i+3]) for i in range(0,len(plte),3)]
    alpha=list(trns or b'')
    rgba=[]; indexed=None
    if ctype==3:
        if not pal: raise ValueError('indexed PNG has no palette')
        indexed=bytearray()
        for row in rows:
            for idx in row:
                indexed.append(idx)
                r,g,bb=pal[idx] if idx<len(pal) else (0,0,0)
                a=alpha[idx] if idx<len(alpha) else 255
                rgba.append((r,g,bb,a))
    elif ctype==2:
        for row in rows:
            for x in range(w):
                r,g,bb=row[x*3:x*3+3]; rgba.append((r,g,bb,255))
    elif ctype==6:
        for row in rows:
            for x in range(w):
                r,g,bb,a=row[x*4:x*4+4]; rgba.append((r,g,bb,a))
    elif ctype==0:
        for row in rows:
            for v in row: rgba.append((v,v,v,255))
    elif ctype==4:
        for row in rows:
            for x in range(w):
                v,a=row[x*2:x*2+2]; rgba.append((v,v,v,a))
    return w,h,rgba,indexed,pal

def _nearest_palette_index(rgb, target, limit=255, indices=None):
    """Perceptual-ish nearest entry; index 255 is reserved for transparency.

    ``indices`` can constrain conversion to a stock-safe palette ramp.  This is
    important for Crusader UI elements whose palette indices are semantically
    significant at runtime (for example quick-save/load green/red text ramps).
    """
    r,g,b=rgb
    # Weight green most strongly, then red, then blue.  This is cheap enough for
    # DOS-era UI assets while avoiding visibly poor Euclidean matches.
    candidates=list(indices) if indices is not None else range(min(limit,len(target)))
    best=None; bestd=None
    for j in candidates:
        if j<0 or j>=min(limit,len(target)): continue
        tr,tg,tb=target[j]
        dr=r-tr; dg=g-tg; db=b-tb
        d=30*dr*dr + 59*dg*dg + 11*db*db
        if bestd is None or d<bestd:
            bestd=d; best=j
    if best is None: raise ValueError('empty palette candidate set')
    return best


def quantize_to_palette(path:Path|str,palette:list[tuple[int,int,int]],transparent_index:int=255,
                        dither:str='auto',allowed_indices=None)->tuple[int,int,bytearray,int]:
    """Map a PNG to an exact Crusader palette.

    ``dither='auto'`` is deliberately conservative: if every opaque source RGB
    already exists in the target palette, pixels are mapped exactly with *no*
    error diffusion.  Only genuinely out-of-palette RGB is dithered.  This keeps
    hand-edited pixel art crisp while still making arbitrary RGB/PNG edits safe.

    The dither is serpentine Floyd-Steinberg.  Error never crosses a transparent
    pixel, and palette index 255 is reserved for transparency.
    """
    w,h,rgba,indexed,srcpal=read_png(path)
    target=list(palette[:256])
    while len(target)<256: target.append((0,0,0))

    allowed=None
    if allowed_indices is not None:
        allowed=[]
        seen=set()
        for v in allowed_indices:
            j=int(v)
            if not (0<=j<255): raise ValueError(f'invalid allowed palette index: {j}')
            if j not in seen: seen.add(j); allowed.append(j)
        if not allowed: raise ValueError('allowed palette index set is empty')

    # Exact indexed palette fast path: preserve the user's indices byte-for-byte
    # when the PNG was already authored against the game's exact palette.  A
    # constrained stock-ramp conversion deliberately bypasses this path so that
    # duplicate RGB entries (notably black) resolve to the intended runtime index.
    if allowed is None and indexed is not None and len(srcpal)>=256 and all(tuple(srcpal[i])==tuple(target[i]) for i in range(256)):
        out=bytearray(indexed); changed=0
        for i,(_,_,_,a) in enumerate(rgba):
            if a<128 and out[i]!=transparent_index:
                out[i]=transparent_index; changed+=1
        return w,h,out,changed

    rgb_to_idx={}
    candidates=allowed if allowed is not None else range(255)
    for j in candidates:
        rgb_to_idx.setdefault(tuple(target[j]),j)
    opaque=[a>=128 for _,_,_,a in rgba]
    all_exact=all((not opaque[i]) or tuple(rgba[i][:3]) in rgb_to_idx for i in range(len(rgba)))
    mode=str(dither or 'auto').strip().lower()
    if mode in ('none','off','nearest') or (mode=='auto' and all_exact):
        out=bytearray(w*h); changed=0; cache={}
        for i,(r,g,b,a) in enumerate(rgba):
            if a<128:
                out[i]=transparent_index; continue
            key=(r,g,b)
            idx=rgb_to_idx.get(key)
            if idx is None:
                idx=cache.get(key)
                if idx is None:
                    idx=_nearest_palette_index(key,target,255,allowed); cache[key]=idx
                changed+=1
            out[i]=idx
        return w,h,out,changed

    if mode not in ('auto','fs','floyd','floyd-steinberg','serpentine'):
        raise ValueError(f'unsupported dither mode: {dither}')

    # Work in source sRGB values.  For tiny UI rasters this gives stable,
    # predictable results and matches the VGA palette's authored appearance.
    work=[[float(r),float(g),float(b)] for r,g,b,a in rgba]
    out=bytearray(w*h); changed=0; cache={}
    def add_err(nx,ny,er,eg,eb,weight):
        if nx<0 or nx>=w or ny<0 or ny>=h: return
        ni=ny*w+nx
        if not opaque[ni]: return
        q=work[ni]
        q[0]=min(255.0,max(0.0,q[0]+er*weight))
        q[1]=min(255.0,max(0.0,q[1]+eg*weight))
        q[2]=min(255.0,max(0.0,q[2]+eb*weight))

    for y in range(h):
        reverse=bool(y&1)
        xs=range(w-1,-1,-1) if reverse else range(w)
        for x in xs:
            i=y*w+x
            if not opaque[i]:
                out[i]=transparent_index; continue
            rr,gg,bb=work[i]
            key=(int(round(rr)),int(round(gg)),int(round(bb)))
            idx=rgb_to_idx.get(key)
            if idx is None:
                idx=cache.get(key)
                if idx is None:
                    idx=_nearest_palette_index((rr,gg,bb),target,255,allowed); cache[key]=idx
            out[i]=idx
            tr,tg,tb=target[idx]
            sr,sg,sb=rgba[i][:3]
            if (tr,tg,tb)!=(sr,sg,sb): changed+=1
            er,eg,eb=rr-tr,gg-tg,bb-tb
            if not reverse:
                add_err(x+1,y,  er,eg,eb,7/16)
                add_err(x-1,y+1,er,eg,eb,3/16)
                add_err(x,y+1,  er,eg,eb,5/16)
                add_err(x+1,y+1,er,eg,eb,1/16)
            else:
                add_err(x-1,y,  er,eg,eb,7/16)
                add_err(x+1,y+1,er,eg,eb,3/16)
                add_err(x,y+1,  er,eg,eb,5/16)
                add_err(x-1,y+1,er,eg,eb,1/16)
    return w,h,out,changed

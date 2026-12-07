"""Native No Regret FLX and Crusader 32-bit shape-font encoder.

All parsing is bounds-checked. Only explicitly selected font objects/frames are changed.
Sprite layout verified against the supplied original FONTS.FLX and decoded shape
frames. Font pixel index 8 matches stock FMV text ink.
"""
from __future__ import annotations
import struct

class FontError(ValueError): pass

def u32(raw,p):
    if p < 0 or p+4 > len(raw): raise FontError('uint32 outside buffer')
    return struct.unpack_from('<I',raw,p)[0]

def parse_flx(raw:bytes):
    if len(raw)<128 or raw[:80]!=b'\x1a'*80: raise FontError('Invalid FLX header')
    count=u32(raw,84)
    if count!=256: raise FontError('Unexpected FLX slot count')
    if len(raw)<128+count*8:raise FontError('FLX table is truncated')
    objects=[]
    occupied=[]
    for i in range(count):
        o,l=struct.unpack_from('<II',raw,128+i*8)
        if l and (o<128+count*8 or o+l>len(raw)):
            raise FontError(f'FLX object {i} outside file')
        if l:occupied.append((o,o+l,i))
        objects.append(raw[o:o+l] if l else b'')
    for a,b in zip(sorted(occupied),sorted(occupied)[1:]):
        if a[1]>b[0]:raise FontError(f'FLX object overlap: {a[2]} {b[2]}')
    return objects

def rebuild_flx(original:bytes,objects:list[bytes]):
    if len(objects)!=256:raise FontError('expected 256 FLX slots')
    original_objs=parse_flx(original)
    header=bytearray(original[:128+256*8])
    positions=[]
    for i in range(256):
        p,l=struct.unpack_from('<II',original,128+8*i)
        if l:positions.append((p,i))
    positions.sort()
    out=bytearray(header)
    for _,i in positions:
        b=objects[i]
        if not b:raise FontError('cannot erase existing object')
        struct.pack_into('<II',out,128+8*i,len(out),len(b))
        out+=b
    for i,b in enumerate(objects):
        if b and not original_objs[i]:
            struct.pack_into('<II',out,128+8*i,len(out),len(b));out+=b
    # FLX archive length field is zero in the user's stock source; preserve it.
    result=bytes(out)
    new_objs=parse_flx(result)
    if new_objs!=objects:raise FontError('FLX rebuild mismatch')
    return result

def parse_font(raw:bytes):
    if len(raw)<6:raise FontError('font header truncated')
    maxw,maxh,n=struct.unpack_from('<HHH',raw)
    if not n or n>8192 or 6+8*n>len(raw):raise FontError('font frame directory invalid')
    frames=[]
    for k in range(n):
        o,l=struct.unpack_from('<II',raw,6+8*k)
        if o<6+8*n or l<20 or o+l>len(raw):raise FontError(f'font frame {k} malformed')
        frames.append(raw[o:o+l])
    return maxw,maxh,frames

def rebuild_font(maxw,maxh,frames):
    if not 0<maxw<512 or not 0<maxh<512:raise FontError('bad font geometry')
    raw=bytearray(struct.pack('<HHH',maxw,maxh,len(frames))+bytes(8*len(frames)))
    for i,frame in enumerate(frames):
        struct.pack_into('<II',raw,6+8*i,len(raw),len(frame))
        raw+=frame
    if parse_font(bytes(raw))!=(maxw,maxh,frames):raise FontError('font reserialization mismatch')
    return bytes(raw)

def decode_frame(frame:bytes):
    if len(frame)<20:raise FontError('frame too short')
    compression,w,h,xoff,yoff=struct.unpack_from('<IIIII',frame,0)
    if compression not in (0,1) or not(1<=w<=1024 and 1<=h<=1024) or 20+4*h>len(frame):
        raise FontError('frame invalid header')
    rows=[]
    for y in range(h):
        pos=20+4*y+u32(frame,20+4*y)
        if pos<20+4*h or pos>=len(frame):raise FontError('frame row pointer invalid')
        row=[0]*w;x=0
        while x<w:
            if pos>=len(frame):raise FontError('row truncated')
            x+=frame[pos];pos+=1
            if x>=w: break
            if pos>=len(frame):raise FontError('row run length missing')
            l=frame[pos];pos+=1
            run=(l&1) if compression else 0
            if compression:l>>=1
            if not l or x+l>w:raise FontError('row run overflow')
            if run:
                if pos>=len(frame):raise FontError('row repeat missing')
                val=frame[pos];pos+=1
                row[x:x+l]=[val]*l
            else:
                if pos+l>len(frame):raise FontError('row literal truncated')
                row[x:x+l]=frame[pos:pos+l];pos+=l
            x+=l
        rows.append(row)
    return rows

def encode_frame(pixels:list[list[int]],xoff=0,yoff=0,ink=8):
    h=len(pixels)
    if not h:raise FontError('height zero')
    w=len(pixels[0]);
    if not w or w>255 or h>255 or any(len(r)!=w for r in pixels):raise FontError('invalid bitmap dimensions')
    header=bytearray(struct.pack('<IIIII',0,w,h,xoff,yoff)+bytes(h*4))
    for y,row in enumerate(pixels):
        ptr=20+4*y
        struct.pack_into('<I',header,ptr,len(header)-ptr)
        x=0
        while x<w:
            skip=0
            while x<w and not row[x]:skip+=1;x+=1
            header.append(skip)
            if x>=w: break
            k=x
            while x<w and row[x]:x+=1
            n=x-k
            header.append(n)
            header+=bytes(row[k:x])
    result=bytes(header)
    if decode_frame(result)!=pixels:raise FontError('roundtrip test failed')
    return result


def glyph_bitmap(ch:str,font_path:str,box=(9,9),size=10):
    from PIL import Image,ImageDraw,ImageFont
    if len(ch)!=1:raise FontError('not a single character')
    w,h=box
    font=ImageFont.truetype(font_path,size)
    # Grayscale render then avoid noisy 1px anti-aliasing remnants.
    canvas=Image.new('L',(32,32));d=ImageDraw.Draw(canvas)
    bbox=d.textbbox((0,0),ch,font=font)
    d.text((-bbox[0]+2,-bbox[1]+2),ch,font=font,fill=255)
    crop=canvas.crop((2,2,2+max(1,bbox[2]-bbox[0]),2+max(1,bbox[3]-bbox[1])))
    if crop.width>w or crop.height>h:
        crop.thumbnail((w,h),resample=Image.Resampling.LANCZOS)
    target=Image.new('L',box)
    target.paste(crop,((w-crop.width)//2,(h-crop.height)//2))
    result=[[8 if target.getpixel((x,y))>=100 else 0 for x in range(w)] for y in range(h)]
    if not any(any(x for x in r) for r in result): raise FontError(f'blank glyph: {ch}')
    return result


def decode_frame_masked(frame: bytes):
    """Decode RLE while preserving opaque palette index zero.

    Returns (pixels, opaque), with opaque[y][x] True for *any* RLE painted
    pixel, including value 0. Unlike legacy decode_frame(), transparency is
    not inferred from the pixel's numerical value.
    """
    if len(frame)<20:raise FontError('frame too short')
    comp,w,h,xoff,yoff=struct.unpack_from('<IIIII',frame)
    if comp not in (0,1) or not 1<=w<=1024 or not 1<=h<=1024 or 20+4*h>len(frame):
        raise FontError('frame invalid header')
    pixels=[];masks=[]
    for y in range(h):
        pos=20+4*y+u32(frame,20+4*y)
        if not 20+4*h<=pos<len(frame):raise FontError('invalid row pointer')
        row=[0]*w;mask=[False]*w;x=0
        while x<w:
            if pos>=len(frame):raise FontError('row skip truncated')
            x+=frame[pos];pos+=1
            if x>=w:break
            if pos>=len(frame):raise FontError('row run length missing')
            encoded=frame[pos];pos+=1
            repeated=bool(encoded&1) if comp else False
            count=(encoded>>1) if comp else encoded
            if count==0 or x+count>w:raise FontError('invalid run length')
            if repeated:
                if pos>=len(frame):raise FontError('row repeated color truncated')
                row[x:x+count]=[frame[pos]]*count;pos+=1
            else:
                if pos+count>len(frame):raise FontError('row literal truncated')
                row[x:x+count]=frame[pos:pos+count];pos+=count
            mask[x:x+count]=[True]*count;x+=count
        pixels.append(row);masks.append(mask)
    return pixels,masks


def encode_frame_masked(pixels, opaque, xoff=0, yoff=0):
    """Encode a masked bitmap losslessly (including opaque color 0 pixels).

    Uses an uncompressed literal RLE run format. Intended for *new* glyph
    generation only. Does not modify any existing font in R54.
    """
    h=len(pixels)
    if h==0 or len(opaque)!=h:raise FontError('bad masked frame height')
    w=len(pixels[0])
    if not 1<=w<=255 or h>255 or any(len(p)!=w or len(m)!=w for p,m in zip(pixels,opaque)):
        raise FontError('bad masked frame dimensions')
    out=bytearray(struct.pack('<IIIII',0,w,h,xoff,yoff)+bytes(h*4))
    for y in range(h):
        offset=20+4*y
        struct.pack_into('<I',out,offset,len(out)-offset)
        row=pixels[y];mask=opaque[y];x=0
        if any(type(c)!=int or not 0<=c<=255 for c in row):
            raise FontError('invalid pixel color')
        if any(c != 0 and not m for c,m in zip(row,mask)):
            raise FontError('nonzero color on transparent pixel is not representable')
        while x<w:
            skipped=0
            while x<w and not mask[x]:skipped+=1;x+=1
            out.append(skipped)
            if x>=w:break
            begin=x
            while x<w and mask[x]:x+=1
            length=x-begin
            if length>255:raise FontError('paint run too long')
            out.append(length);out.extend(row[begin:x])
    data=bytes(out)
    if decode_frame_masked(data)!=(pixels,opaque):raise FontError('masked font roundtrip failed')
    return data

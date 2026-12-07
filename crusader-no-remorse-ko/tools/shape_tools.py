from __future__ import annotations
import struct
from dataclasses import dataclass
from pathlib import Path

TRANSPARENT = 255

@dataclass
class Frame:
    compression: int
    width: int
    height: int
    xoff: int
    yoff: int
    pixels: bytearray
    table_unknown: int = 0


def u24(data: bytes, pos: int) -> int:
    return data[pos] | (data[pos+1] << 8) | (data[pos+2] << 16)


def put_u24(v: int) -> bytes:
    if not 0 <= v <= 0xFFFFFF:
        raise ValueError('u24 overflow')
    return bytes((v & 0xff, (v >> 8) & 0xff, (v >> 16) & 0xff))


def decode_shape(data: bytes) -> tuple[int, int, list[Frame | None]]:
    if len(data) < 6:
        raise ValueError('short shape')
    nominal_w, nominal_h, count = struct.unpack_from('<HHH', data, 0)
    if 6 + 8 * count > len(data):
        raise ValueError('bad shape table')
    frames: list[Frame | None] = []
    for i in range(count):
        p = 6 + 8 * i
        off = u24(data, p)
        unknown = data[p+3]
        length = struct.unpack_from('<I', data, p+4)[0]
        if not off or not length:
            frames.append(None)
            continue
        if off + 20 > len(data):
            raise ValueError(f'bad frame offset {i}')
        comp, w, h, xo, yo = struct.unpack_from('<Iiiii', data, off)
        if w < 0 or h < 0 or w > 4096 or h > 4096:
            raise ValueError(f'bad frame dimensions {i}')
        q = off + 20
        if q + 4*h > len(data):
            raise ValueError(f'bad line table {i}')
        line_rel = []
        for y in range(h):
            stored = struct.unpack_from('<I', data, q + y*4)[0]
            line_rel.append(stored - (h-y)*4)
        rle0 = q + 4*h
        pix = bytearray([TRANSPARENT]) * (w*h)
        for y in range(h):
            rp = rle0 + line_rel[y]
            x = 0
            guard = 0
            while x < w:
                guard += 1
                if guard > 10000 or rp >= len(data):
                    raise ValueError(f'bad rle {i}:{y}')
                skip = data[rp]
                rp += 1
                x += skip
                if x >= w:
                    break
                if rp >= len(data):
                    raise ValueError('truncated dlen')
                raw_dlen = data[rp]
                rp += 1
                run = False
                dlen = raw_dlen
                if comp:
                    run = bool(raw_dlen & 1)
                    dlen = raw_dlen >> 1
                if dlen == 0:
                    raise ValueError('zero dlen')
                if run:
                    if rp >= len(data):
                        raise ValueError('truncated run')
                    v = data[rp]
                    rp += 1
                    for k in range(min(dlen, w-x)):
                        pix[y*w+x+k] = v
                else:
                    if rp+dlen > len(data):
                        raise ValueError('truncated literal')
                    for k in range(min(dlen, w-x)):
                        pix[y*w+x+k] = data[rp+k]
                    rp += dlen
                x += dlen
        frames.append(Frame(int(bool(comp)), w, h, xo, yo, pix, unknown))
    return nominal_w, nominal_h, frames


def _emit_compressed_opaque(seg: bytes) -> bytes:
    """Encode an opaque segment using Crusader compressed literal/run packets."""
    out = bytearray()
    n = len(seg)
    i = 0
    while i < n:
        # A repeated run of >=3 pixels is cheaper as a run packet.
        run = 1
        while i + run < n and seg[i+run] == seg[i] and run < 127:
            run += 1
        if run >= 3:
            out.append((run << 1) | 1)
            out.append(seg[i])
            i += run
            continue

        start = i
        i += run
        while i < n and (i-start) < 127:
            r = 1
            while i + r < n and seg[i+r] == seg[i] and r < 127:
                r += 1
            if r >= 3:
                break
            if (i-start) + r > 127:
                break
            i += r
        lit = seg[start:i]
        if not lit:
            raise ValueError('internal empty literal')
        out.append(len(lit) << 1)
        out.extend(lit)
    return bytes(out)


def _encode_row_compressed(row: bytes) -> bytes:
    """Crusader compressed row: skip byte + one or more run/literal packets.

    Each packet is preceded by its own transparent skip. Long opaque areas are
    packetized at 127 pixels, matching the original GUMPS encoder. A transparent
    gap larger than 255 pixels cannot be represented without an intervening
    opaque packet; original trimmed shapes avoid that case and the patcher keeps
    structural/background pixels intact for the same reason.
    """
    w = len(row)
    out = bytearray()
    x = 0
    while x < w:
        s = x
        while x < w and row[x] == TRANSPARENT:
            x += 1
        skip = x - s
        if skip > 255:
            raise ValueError(f'transparent skip {skip} exceeds Crusader row limit')
        out.append(skip)
        if x >= w:
            break

        # One opaque segment can itself be >127; emit multiple packets and use a
        # zero skip between adjacent packets.
        e = x
        while e < w and row[e] != TRANSPARENT:
            e += 1
        seg = row[x:e]
        enc = _emit_compressed_opaque(seg)
        # _emit_compressed_opaque returns packet stream without skip bytes.
        # Split it back into packets to add skip=0 between each packet.
        p = 0
        first = True
        while p < len(enc):
            raw = enc[p]
            p += 1
            run = bool(raw & 1)
            ln = raw >> 1
            payload_len = 1 if run else ln
            payload = enc[p:p+payload_len]
            p += payload_len
            if not first:
                out.append(0)
            out.append(raw)
            out.extend(payload)
            first = False
        x = e
    return bytes(out)


def encode_shape(nominal_w: int, nominal_h: int, frames: list[Frame | None], *, reuse_rows: bool = False) -> bytes:
    header = bytearray(struct.pack('<HHH', nominal_w, nominal_h, len(frames)))
    table = bytearray(8*len(frames))
    body = bytearray()
    base = 6 + len(table)
    for i, f in enumerate(frames):
        if f is None:
            continue
        lines = []
        rle = bytearray()
        # Stock Crusader FONTS already reuses identical scanline offsets within
        # a single frame. This is a lossless storage optimization, not a new
        # decoder feature; leave GUMP/ordinary shape encoding unchanged.
        seen_rows = {} if reuse_rows else None
        # Always emit the well-supported compressed form. It handles wide GUMPs
        # such as DIFFICULTY LEVEL (270px) and the 314px menu frame.
        comp = 1
        for y in range(f.height):
            row = bytes(f.pixels[y*f.width:(y+1)*f.width])
            encoded = _encode_row_compressed(row)
            if seen_rows is not None and encoded in seen_rows:
                lines.append(seen_rows[encoded])
            else:
                lines.append(len(rle))
                if seen_rows is not None:
                    seen_rows[encoded] = len(rle)
                rle.extend(encoded)
        fh = bytearray(struct.pack('<Iiiii', comp, f.width, f.height, f.xoff, f.yoff))
        for y, rel in enumerate(lines):
            fh.extend(struct.pack('<I', rel + (f.height-y)*4))
        frame_data = bytes(fh + rle)
        off = base + len(body)
        p = i*8
        table[p:p+3] = put_u24(off)
        table[p+3] = f.table_unknown & 0xff
        struct.pack_into('<I', table, p+4, len(frame_data))
        body.extend(frame_data)
    return bytes(header + table + body)


def read_flx(path: Path) -> tuple[bytearray, list[bytes]]:
    data = bytearray(path.read_bytes())
    if len(data) < 0x80:
        raise ValueError('short FLX')
    count = struct.unpack_from('<I', data, 0x54)[0]
    if 0x80 + count*8 > len(data):
        raise ValueError('bad FLX directory')
    objs=[]
    for i in range(count):
        off,size=struct.unpack_from('<II',data,0x80+i*8)
        objs.append(bytes(data[off:off+size]) if off and size else b'')
    return data[:0x80], objs


def write_flx(path: Path, header128: bytes, objects: list[bytes]) -> None:
    count=len(objects)
    if len(header128)!=0x80:
        raise ValueError('FLX header must be 128 bytes')
    out=bytearray(header128)
    struct.pack_into('<I',out,0x54,count)
    out.extend(b'\0'*(count*8))
    for i,obj in enumerate(objects):
        if not obj:
            continue
        off=len(out)
        out.extend(obj)
        struct.pack_into('<II',out,0x80+i*8,off,len(obj))
    path.write_bytes(out)

# Crusader font object 2 uses a compact legacy directory: 4-byte absolute
# offsets instead of the normal 8-byte offset/length entries.  The frame body
# itself is the same Crusader shape-frame format.
def _decode_frame_at(data: bytes, off: int) -> Frame:
    if off + 20 > len(data):
        raise ValueError('short frame')
    comp, w, h, xo, yo = struct.unpack_from('<Iiiii', data, off)
    if w < 0 or h < 0 or w > 4096 or h > 4096:
        raise ValueError('bad frame dimensions')
    q = off + 20
    if q + 4*h > len(data):
        raise ValueError('bad line table')
    line_rel=[]
    for y in range(h):
        stored=struct.unpack_from('<I',data,q+y*4)[0]
        line_rel.append(stored-(h-y)*4)
    rle0=q+4*h
    pix=bytearray([TRANSPARENT])*(w*h)
    for y in range(h):
        rp=rle0+line_rel[y]; x=0; guard=0
        while x<w:
            guard+=1
            if guard>10000 or rp>=len(data): raise ValueError('bad frame rle')
            skip=data[rp]; rp+=1; x+=skip
            if x>=w: break
            if rp>=len(data): raise ValueError('truncated dlen')
            raw=data[rp]; rp+=1
            run=bool(comp and (raw&1)); ln=(raw>>1) if comp else raw
            if ln==0: raise ValueError('zero dlen')
            if run:
                if rp>=len(data): raise ValueError('truncated run')
                v=data[rp]; rp+=1
                for k in range(min(ln,w-x)): pix[y*w+x+k]=v
            else:
                if rp+ln>len(data): raise ValueError('truncated literal')
                for k in range(min(ln,w-x)): pix[y*w+x+k]=data[rp+k]
                rp+=ln
            x+=ln
    return Frame(int(bool(comp)),w,h,xo,yo,pix)


def decode_font_shape(data: bytes) -> tuple[int,int,list[Frame|None],str]:
    """Decode either the regular shape directory or the compact font directory.

    Returns (nominal_w, nominal_h, frames, directory_kind).
    """
    try:
        nw,nh,frames=decode_shape(data)
        return nw,nh,frames,'regular'
    except Exception as regular_error:
        if len(data)<6: raise regular_error
        nw,nh,count=struct.unpack_from('<HHH',data,0)
        if 6+4*count>len(data): raise regular_error
        offs=[struct.unpack_from('<I',data,6+4*i)[0] for i in range(count)]
        nonzero=[o for o in offs if o]
        if not nonzero or min(nonzero)<6+4*count or any(o>=len(data) for o in nonzero):
            raise regular_error
        frames=[]
        for o in offs:
            frames.append(_decode_frame_at(data,o) if o else None)
        return nw,nh,frames,'compact4'


def _encode_frame_body(f: Frame, *, reuse_rows: bool = False) -> bytes:
    lines=[]; rle=bytearray(); comp=1
    seen_rows = {} if reuse_rows else None
    for y in range(f.height):
        row=bytes(f.pixels[y*f.width:(y+1)*f.width])
        encoded=_encode_row_compressed(row)
        if seen_rows is not None and encoded in seen_rows:
            lines.append(seen_rows[encoded])
        else:
            lines.append(len(rle))
            if seen_rows is not None:
                seen_rows[encoded]=len(rle)
            rle.extend(encoded)
    out=bytearray(struct.pack('<Iiiii',comp,f.width,f.height,f.xoff,f.yoff))
    for y,rel in enumerate(lines):
        out.extend(struct.pack('<I',rel+(f.height-y)*4))
    out.extend(rle)
    return bytes(out)


def encode_font_shape(nominal_w:int, nominal_h:int, frames:list[Frame|None], directory_kind='regular', *, reuse_rows:bool=False)->bytes:
    if directory_kind!='compact4':
        return encode_shape(nominal_w,nominal_h,frames, reuse_rows=reuse_rows)
    header=bytearray(struct.pack('<HHH',nominal_w,nominal_h,len(frames)))
    table=bytearray(4*len(frames)); body=bytearray(); base=6+len(table)
    for i,f in enumerate(frames):
        if f is None: continue
        fd=_encode_frame_body(f, reuse_rows=reuse_rows); off=base+len(body)
        struct.pack_into('<I',table,i*4,off); body.extend(fd)
    return bytes(header+table+body)

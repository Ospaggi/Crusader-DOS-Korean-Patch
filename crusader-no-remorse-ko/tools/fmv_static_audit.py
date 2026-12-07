"""Read-only No Remorse CD/digital FMV / NE diagnostic (does NOT run game FMVs).

Usage: python tools/fmv_static_audit.py --stock-exe path --patched-exe path
           [--iso extracted.iso] [--fonts patched_fonts.flx] [--output report.json]
Offline standard library only; never creates/writes game files.
"""
from __future__ import annotations
import argparse, hashlib, json, struct, sys
from pathlib import Path
from runtime_patch import (_seg_info, _internal_reloc_target,
    _build_seg15_obj4_evict_helper,_build_seg15_obj18_evict_helper,
    _build_seg22_obj4_force_miss_wrapper)
from shape_tools import read_flx, decode_font_shape

SCENE_NAMES=('05D.AVI','17A.AVI','18A.AVI','18B.AVI','18C.AVI','18D.AVI',
             '18E.AVI','20A.AVI','20B.AVI','20C.AVI','21D.AVI')
STOCK_HASH='dd0e9eea3547ee0c61a7f016a19978a4222ac37ba2def169c2a216d4231acbe3'

def sha(data):return hashlib.sha256(data).hexdigest()
DIGITAL_HASH='60dfc1b3deac042e9a177b60a612f3a76828f6206995bcc4740cc7b35ab15636'

def check_ne(stock:bytes, patched:bytes)->dict:
 digest=sha(stock)
 if digest not in (STOCK_HASH,DIGITAL_HASH):raise ValueError('unsupported stock CRUSADER.EXE SHA-256')
 digital=digest==DIGITAL_HASH
 def sn(n):return n-1 if digital else n
 a,b=bytearray(stock),bytearray(patched)
 s15,s22,s143=sn(15),sn(22),sn(143)
 pairs={}
 for seg in (s15,s22,s143):
  p=_seg_info(a,seg); q=_seg_info(b,seg)
  pairs[seg]={'stock_length':p[2],'patched_length':q[2],
              'added_length':q[2]-p[2],'stock_reloc_offset':p[1]+p[2],
              'patched_reloc_offset':q[1]+q[2]}
 l15=_seg_info(a,s15)[2]; l22=_seg_info(a,s22)[2]
 helper4,free4=_build_seg15_obj4_evict_helper(l15)
 helper18,free18=_build_seg15_obj18_evict_helper(l15+len(helper4))
 wrap4,call4,jmp4=_build_seg22_obj4_force_miss_wrapper(l22)
 wrap18,call18,jmp18=_build_seg22_obj4_force_miss_wrapper(l22+len(wrap4))
 # Independent explicit operand locations in each 59-byte helper.
 def digital_helper(h):
  if not digital:return h
  h=bytearray(h)
  for pos,old,new in ((5,0x48e8,0x4896),(9,0x48ea,0x4898),(15,0x48e8,0x4896),(31,0x0d8c,0x0d3c)):
   if struct.unpack_from('<H',h,pos)[0]!=old:raise ValueError('unexpected helper operand')
   struct.pack_into('<H',h,pos,new)
  return bytes(h)
 for seg,base,payload in ((s15,l15,digital_helper(helper4)+digital_helper(helper18)),(s22,l22,wrap4+wrap18)):
  _,off,_,_,_,_=_seg_info(a,seg)
  if patched[off+base:off+base+len(payload)]!=payload:raise ValueError(f'segment {seg} helper bytes differ')
 callsites=((s22,0x3a75,(s143,0x3f77),(s22,l22)),
            (s22,0x3a94,(s143,0x4060),(s22,l22+10)),
            (s22,0x3aea,(s143,0x4169),(s143,0x4169)),
            (sn(126),0x0d77,(s143,0x3f77),(s143,0x3f77)),
            (sn(126),0x0d9d,(s143,0x3f77),(s143,0x3f77)),
            (sn(128),0x035c,(s143,0x3f77),(s143,0x3f77)),
            (s22,0x3a50,(s143,0x3f77),(s143,0x3f77)))
 for seg,src,old,new in callsites:
  if _internal_reloc_target(a,seg,src)!=(3,0,*old) or _internal_reloc_target(b,seg,src)!=(3,0,*new):
   raise ValueError(f'callsite relocation differs: {seg}:{src:04X}')
 targets=[(s15,free4,sn(14),0x091a),(s15,free18,sn(14),0x091a),
          (s22,call4,s15,l15),(s22,jmp4,s143,0x3f77),
          (s22,call18,s15,l15+len(helper4)),(s22,jmp18,s143,0x4060)]
 for seg,src,tseg,toff in targets:
  if _internal_reloc_target(b,seg,src)!=(3,0,tseg,toff):raise ValueError(f'helper relocation {seg}:{src:04X}')
 return {'profile':'digital_145' if digital else 'cd_v123',
         'stock_sha256':digest,'patched_sha256':sha(patched),
         'segments':pairs,'object4_helper_length':len(helper4),
         'object18_helper_length':len(helper18),'relocations_checked':len(targets)+len(callsites),
         'interpretation':'static bytes and relocations only; does not establish pointer lifetime or actual playback'}

def isorecords(f, extent:int, size:int):
 sect=2048;f.seek(extent*sect);b=f.read(size);pos=0
 while pos<len(b):
  n=b[pos]
  if not n:pos=((pos//sect)+1)*sect;continue
  r=b[pos:pos+n];pos+=n
  if len(r)<34:raise ValueError('truncated ISO9660 directory record')
  name=r[33:33+r[32]].decode('ascii','replace').split(';')[0]
  if name in ('\x00','\x01'):continue
  yield name,int.from_bytes(r[2:6],'little'),int.from_bytes(r[10:14],'little'),bool(r[25]&2)

def iso_media(iso:Path)->dict:
 with iso.open('rb') as f:
  f.seek(16*2048);p=f.read(2048)
  if p[1:6]!=b'CD001':raise ValueError('not an ISO9660 PVD at sector 16')
  e=int.from_bytes(p[158:162],'little');s=int.from_bytes(p[166:170],'little')
  entry=next((x for x in isorecords(f,e,s) if x[0]=='FLICS' and x[3]),None)
  if entry is None:raise ValueError('FLICS directory missing from ISO')
  entries=list(isorecords(f,entry[1],entry[2]))
  txts=[x for x in entries if x[0].upper().endswith('.TXT') and not x[3]]
  movies={x[0].upper():x for x in entries if x[0].upper().endswith('.AVI') and not x[3]}
  result={'iso_bytes':iso.stat().st_size,'original_flics_txt_count':len(txts),'avi_count':len(movies),'scenes':{}}
  for name in SCENE_NAMES:
   if name not in movies:
    result['scenes'][name]={'error':'missing AVI'};continue
   _,ext,size,_=movies[name];f.seek(ext*2048);h=f.read(min(65536,size))
   if len(h)<12 or h[:4]!=b'RIFF' or h[8:12]!=b'AVI ':
    result['scenes'][name]={'error':'AVI RIFF header invalid','bytes':size};continue
   pos=h.find(b'avih')
   if pos<0 or pos+8+56>len(h):
    result['scenes'][name]={'error':'AVI main header not in first 64KiB','bytes':size};continue
   values=struct.unpack_from('<14I',h,pos+8)
   uspf,total,streams,width,height=values[0],values[4],values[6],values[8],values[9]
   result['scenes'][name]={'bytes':size,'riff_declared_size':struct.unpack_from('<I',h,4)[0]+8,
       'bytes_outside_declared_riff':size-(struct.unpack_from('<I',h,4)[0]+8),
       'frames_header':total,'microseconds_per_frame':uspf,'fps_approx':round(1e6/uspf,3) if uspf else None,
       'streams':streams,'width':width,'height':height,'duration_seconds_approx':round(total*uspf/1e6,3)}
  return result

def fonts_audit(path:Path)->dict:
 _,obj=read_flx(path)
 if len(obj)<=18 or obj[4]!=obj[18]:raise ValueError('font object4/18 not byte-identical')
 nominal=[];total=0;slots=0
 for i,b in enumerate(obj):
  if not b:continue
  from shape_tools import decode_font_shape
  w,h,frames,kind=decode_font_shape(b)
  if i in (4,18):nominal.append((i,w,h,len(frames),len(b)))
  slots+=len(frames)
  total+=sum(f is not None for f in frames)
 return {'flx_sha256':sha(path.read_bytes()),'object4_object18_byte_identical':True,
         'fonts_4_18':nominal,'decoded_non_null_frames':total,'directory_slots':slots}

def main():
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument('--stock-exe',type=Path,required=True);ap.add_argument('--patched-exe',type=Path,required=True)
 ap.add_argument('--iso',type=Path);ap.add_argument('--fonts',type=Path);ap.add_argument('--output',type=Path)
 a=ap.parse_args()
 result={'description':'static/no DOS playback','ne':check_ne(a.stock_exe.read_bytes(),a.patched_exe.read_bytes())}
 if a.iso:result['iso']=iso_media(a.iso)
 if a.fonts:result['fonts']=fonts_audit(a.fonts)
 out=json.dumps(result,indent=2,ensure_ascii=False)+'\n'
 if a.output:a.output.write_text(out,encoding='utf-8')
 else:print(out)
 return 0
if __name__=='__main__':sys.exit(main())

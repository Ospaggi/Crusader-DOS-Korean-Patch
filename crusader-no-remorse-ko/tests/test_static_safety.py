"""Offline regression tests requiring no proprietary Crusader files."""
import hashlib, json, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tools'))
import patch_core
from shape_tools import Frame, encode_font_shape, decode_font_shape, TRANSPARENT
from runtime_patch import _build_seg15_obj4_evict_helper,_build_seg15_obj18_evict_helper,_build_seg22_obj4_force_miss_wrapper

class CoreSafety(unittest.TestCase):
 def test_backup_preflight_refuses_absent_core(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   with self.assertRaisesRegex(patch_core.PatchError,'핵심'):
    patch_core._preflight_restore(root,root/'backup',{'files':{}})
 def test_backup_preflight_refuses_traversal(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d)
   m={'files':{rel:{'size':0,'sha256':'0'*64} for rel in patch_core.SUPPORTED},'created_files':['../outside']}
   with self.assertRaises(patch_core.PatchError):
    patch_core._preflight_restore(root,root/'backup',m)
 def test_helper_is_single_caller_and_object18(self):
  h4,_=_build_seg15_obj4_evict_helper(0x526)
  h18,_=_build_seg15_obj18_evict_helper(0x526+len(h4))
  self.assertEqual(len(h4),len(h18))
  self.assertEqual(h4.count(bytes.fromhex('be0400')),1)
  self.assertEqual(h18.count(bytes.fromhex('be1200')),1)
  self.assertEqual(h4.replace(bytes.fromhex('be0400'),bytes.fromhex('be1200')),h18)
  wrapper,call,jump=_build_seg22_obj4_force_miss_wrapper(0x4486)
  self.assertEqual(wrapper[:1],b'\x9a');self.assertEqual(wrapper[5:6],b'\xea')
  self.assertEqual((call,jump),(0x4487,0x448c))
 def test_font_local_row_alias_preserves_pixels(self):
  pattern=[255,255,3,3,3,4,4,255,255,255]
  px=bytearray(pattern*10)
  fr=[Frame(1,10,10,0,0,px),None,Frame(1,10,10,1,-2,px)]
  for kind in ('regular','compact4'):
   plain=encode_font_shape(10,10,fr,kind,reuse_rows=False)
   opt=encode_font_shape(10,10,fr,kind,reuse_rows=True)
   self.assertLess(len(opt),len(plain))
   a=decode_font_shape(plain);b=decode_font_shape(opt)
   self.assertEqual(a[:2],b[:2]);self.assertEqual(a[3],b[3]);self.assertEqual(len(a[2]),len(b[2]))
   for x,y in zip(a[2],b[2]):
    if x is None:self.assertIsNone(y)
    else:self.assertEqual((x.width,x.height,x.xoff,x.yoff,x.table_unknown,bytes(x.pixels)),
                          (y.width,y.height,y.xoff,y.yoff,y.table_unknown,bytes(y.pixels)))

if __name__=='__main__':unittest.main()

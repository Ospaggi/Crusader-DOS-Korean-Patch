"""Edition selection and output manifest regression (no game binaries needed)."""
import sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import patch_core as p

class Editions(unittest.TestCase):
 def test_exact_stock_profiles(self):
  for name, hashes in p.STOCK_PROFILES.items():
   self.assertEqual(p._stock_profile(dict(hashes)),name)
 def test_mixed_stock_profiles_rejected(self):
  mixed=dict(p.SUPPORTED)
  mixed['CRUSADER.EXE']=p.DIGITAL_SUPPORTED['CRUSADER.EXE']
  self.assertIsNone(p._stock_profile(mixed))
  mixed=dict(p.DIGITAL_SUPPORTED)
  mixed['CRUSADER.EXE']=p.SUPPORTED['CRUSADER.EXE']
  self.assertIsNone(p._stock_profile(mixed))
 def test_unknown_hash_rejected(self):
  hashes=dict(p.DIGITAL_SUPPORTED);hashes['CRUSADER.EXE']='0'*64
  self.assertIsNone(p._stock_profile(hashes))
 def test_edition_manifest_separation(self):
  a=p._load_distribution_manifest('cd_v123')['files']
  b=p._load_distribution_manifest('digital_145')['files']
  self.assertEqual(len(a),139);self.assertEqual(set(a),set(b))
  self.assertEqual({name for name in a if a[name]!=b[name]},{'CRUSADER.EXE','STATIC/FONTS.FLX'})
 def test_fmv_outputs_common(self):
  _,mapping=p.build_charset(ROOT)
  outputs,_=p.build_bundled_fmv(mapping)
  import hashlib
  m=p._load_distribution_manifest('digital_145')['files']
  for name,blob in outputs.items():
   self.assertEqual(hashlib.sha256(blob).hexdigest(),m['FLICS/'+name]['sha256'])

if __name__=='__main__':unittest.main()

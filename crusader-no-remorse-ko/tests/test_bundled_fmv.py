"""Regression tests: no external or temporary stock FLICS source."""
import hashlib, inspect, json, gzip, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import patch_core as p

class BundledFMV(unittest.TestCase):
 def test_all_outputs_match_manifest(self):
  _,mapping=p.build_charset(ROOT)
  outputs,audit=p.build_bundled_fmv(mapping)
  self.assertEqual((audit['files'],audit['sentinels'],audit['frames']),(135,1004,1280))
  manifest=p._load_distribution_manifest()['files']
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); dest=root/'FLICS'
   self.assertFalse(dest.exists())
   p.write_bundled_fmv(outputs,dest,log=lambda *_:None)
   self.assertEqual(list(root.iterdir()),[dest])
   for f in dest.iterdir():
    self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(),manifest['FLICS/'+f.name]['sha256'])
   self.assertEqual(len(list(dest.iterdir())),135)
   self.assertEqual(p.audit_local_fmv_timeline(dest),audit)
   self.assertEqual(p.audit_local_flic_encoding(dest,mapping)['checked'],1004)
 def test_corrupt_asset_is_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   root=Path(d); (root/'assets').mkdir()
   (root/'assets/fmv_timeline_templates.json.gz').write_bytes(b'invalid')
   with patch.object(p,'BASE_DIR',root):
    with self.assertRaises(p.PatchError):
     p.build_bundled_fmv({})
   self.assertFalse((root/'FLICS').exists())
 def test_external_input_removed(self):
  self.assertEqual(list(inspect.signature(p.apply).parameters),['root','log'])
  self.assertEqual(list(inspect.signature(p.restore).parameters),['root','log'])
  self.assertFalse(hasattr(p,'_resolve_flics_source'))
  self.assertFalse(hasattr(p,'_materialize_bundled_flics'))
  self.assertNotIn('--flics',(ROOT/'patch_cli.py').read_text(encoding='utf-8'))
  self.assertNotIn('choose_flics',(ROOT/'Crusader_KO_Patcher.pyw').read_text(encoding='utf-8'))
 def test_in_memory_timeline_rejects_corruption(self):
  _,mapping=p.build_charset(ROOT)
  outputs,_=p.build_bundled_fmv(mapping)
  name=next(n for n,b in outputs.items() if b'@frame' in b)
  outputs[name]=outputs[name].replace(b'@frame',b'@frame BAD',1)
  with self.assertRaises(p.PatchError): p._audit_fmv_timeline_data(outputs)
if __name__=='__main__': unittest.main()

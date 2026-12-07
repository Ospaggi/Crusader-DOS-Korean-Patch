"""Synthetic tests: no original game required."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from patch import installer as p
from patch.delta import apply_delta, fingerprint
import gui_support


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        base=Path(self.temp.name);self.game=base/'game';self.game.mkdir();root=base/'package';root.mkdir()
        self.names=[*p.CORE,*[f'FLICS/{i:02}.IFF' for i in range(72)]]
        self.old={n:('stock '+n).encode() for n in self.names}
        self.new={n:('target '+n).encode() for n in self.names}
        doc={'format':'NOREGRET_STOCK_ONLY_V1','stock':{n:fingerprint(v) for n,v in self.old.items()},'target':{n:fingerprint(v) for n,v in self.new.items()},'delta':{n:[['literal',self.new[n].hex()]] for n in p.CORE}}
        manifest=root/'patch.json';manifest.write_text(json.dumps(doc),encoding='utf-8')
        for n in self.names[3:]:self.put(root,n,self.new[n])
        self.enter(patch.object(p,'ROOT',root));self.enter(patch.object(p,'MANIFEST',manifest))
        for n in p.CORE:self.put(self.game,n,self.old[n])
        self.put(self.game,self.names[3],self.old[self.names[3]])
        self.put(self.game,'KEEP.SAV',b'keep')
        self.before=p.snapshot(self.game,doc);self.doc=doc

    def enter(self,ctx):
        ctx.start();self.addCleanup(ctx.stop)

    @staticmethod
    def put(root,n,raw):
        q=root/n;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(raw)

    def test_roundtrip(self):
        self.assertEqual(p.status(self.game),'STOCK_READY');p.apply(self.game)
        self.assertEqual(p.verify(self.game)['verified_resources'],75)
        self.assertEqual(p.snapshot(self.game,self.doc),self.new);p.apply(self.game);p.restore(self.game)
        self.assertEqual(p.snapshot(self.game,self.doc),self.before);self.assertEqual((self.game/'KEEP.SAV').read_bytes(),b'keep')
        self.assertFalse((self.game/p.BACKUP).exists())

    def test_unbacked_patched_files_rejected(self):
        for n,v in self.new.items():self.put(self.game,n,v)
        self.assertTrue(p.status(self.game).startswith('NOT_READY:'))
        with self.assertRaises(p.PatchError):p.apply(self.game)
        self.assertEqual(p.snapshot(self.game,self.doc),self.new)

    def test_legacy_backup_rejected(self):
        (self.game/'_NO_REGRET_KO_PREVIOUS_BACKUP').mkdir()
        self.assertTrue(p.status(self.game).startswith('NOT_READY:'))
        with self.assertRaises(p.PatchError):p.apply(self.game)

    def test_missing_core_rejected(self):
        (self.game/p.CORE[0]).unlink();self.assertTrue(p.status(self.game).startswith('NOT_READY:'))

    def test_interrupted_recovery(self):
        p.apply(self.game);self.put(self.game,p.CORE[0],self.old[p.CORE[0]]);(self.game/self.names[-1]).unlink()
        self.assertEqual(p.status(self.game),'RECOVERABLE');p.restore(self.game)
        self.assertEqual(p.snapshot(self.game,self.doc),self.before)

    def test_unknown_change_rejected(self):
        p.apply(self.game);self.put(self.game,p.CORE[0],b'unknown');self.assertTrue(p.status(self.game).startswith('NOT_READY:'))
        with self.assertRaises(p.PatchError):p.restore(self.game)
        self.assertEqual((self.game/p.CORE[0]).read_bytes(),b'unknown')

    def test_damaged_backup_rejected(self):
        p.apply(self.game);self.put(self.game/p.BACKUP/'original',p.CORE[0],b'bad')
        with self.assertRaises(p.PatchError):p.restore(self.game)
        self.assertEqual(p.snapshot(self.game,self.doc),self.new)

    def test_damaged_bundle_rejected(self):
        self.put(p.ROOT,self.names[-1],b'bad')
        with self.assertRaises(p.PatchError):p.apply(self.game)
        self.assertEqual(p.snapshot(self.game,self.doc),self.before)

    def test_apply_rollback(self):
        writer=p._write_atomic;count=0
        def fail(q,b):
            nonlocal count
            count+=1
            if count==2:raise OSError('injected')
            writer(q,b)
        with patch.object(p,'_write_atomic',fail):
            with self.assertRaises(OSError):p.apply(self.game)
        self.assertEqual(p.snapshot(self.game,self.doc),self.before);self.assertFalse((self.game/p.BACKUP).exists())

    def test_restore_rollback(self):
        p.apply(self.game);writer=p._write_atomic;count=0
        def fail(q,b):
            nonlocal count
            count+=1
            if count==2:raise OSError('injected')
            writer(q,b)
        with patch.object(p,'_write_atomic',fail):
            with self.assertRaises(OSError):p.restore(self.game)
        self.assertEqual(p.snapshot(self.game,self.doc),self.new);p.verify(self.game)

    def test_delta_bounds(self):
        for ops in ([['copy',-1,2]],[['copy',0,999]],[['literal','ffff']],[['unknown']]):
            with self.assertRaises(ValueError):apply_delta(b'x',ops,fingerprint(b'x'))

    def test_gui_states(self):
        self.assertEqual(gui_support.READY_STATES,{'STOCK_READY'})
        self.assertEqual(gui_support.interpret_status('APPLIED')[0],'installed')
        self.assertEqual(gui_support.interpret_status('RECOVERABLE')[0],'recoverable')
        self.assertEqual(gui_support.interpret_status('R81_READY')[0],'error')


if __name__=='__main__':unittest.main()

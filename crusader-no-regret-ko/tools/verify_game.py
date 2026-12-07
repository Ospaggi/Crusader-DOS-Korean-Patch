"""Test a user-owned stock game in temporary copies (never edit the input)."""
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from patch import installer as p
from patch.delta import fingerprint


def audit(stock):
    doc=p.metadata();original={n:(stock/n).read_bytes() for n in doc['stock']}
    assert all(fingerprint(v)==doc['stock'][n] for n,v in original.items())
    def put(g,n,v):
        q=g/n;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes(v)
    count=0
    for label,names in [('full',list(original)),('no IFF',list(p.CORE)),('partial IFF',[*p.CORE,*list(p.bundle(doc))[::3]])]:
        with tempfile.TemporaryDirectory() as td:
            g=Path(td)
            for n in names:put(g,n,original[n])
            put(g,'KEEP.SAV',b'keep');before=p.snapshot(g,doc)
            assert p.status(g)=='STOCK_READY';p.apply(g);p.verify(g)
            assert all(fingerprint((g/n).read_bytes())==spec for n,spec in doc['target'].items())
            p.restore(g);assert p.snapshot(g,doc)==before and (g/'KEEP.SAV').read_bytes()==b'keep';count+=1
            print(label, 'apply / 75 hashes / restore PASS')
            if label=='no IFF':
                p.apply(g);put(g,p.CORE[0],original[p.CORE[0]]);(g/next(iter(p.bundle(doc)))).unlink()
                assert p.status(g)=='RECOVERABLE';p.restore(g);assert p.snapshot(g,doc)==before
                print('actual interrupted state recovery PASS')
                writer=p._write_atomic;calls=[]
                def fail(q,b):
                    calls.append(q)
                    if len(calls)==2:raise OSError('injected')
                    writer(q,b)
                with patch.object(p,'_write_atomic',fail):
                    try:p.apply(g);raise AssertionError('failure not raised')
                    except OSError:pass
                assert p.snapshot(g,doc)==before and not (g/p.BACKUP).exists()
                print('actual apply failure rollback PASS')
    print(count,'stock-only paths PASS')

if __name__=='__main__':audit(Path(sys.argv[1]))

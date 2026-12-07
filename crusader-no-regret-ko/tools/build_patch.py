"""Generate the standalone recipe from user-owned stock and final target trees."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from patch.delta import fingerprint, apply_delta

CORE = ('REGRET.EXE', 'STATIC/FONTS.FLX', 'USECODE/EUSECODE.FLX')


def operations(old, new):
    # Same-length files keep their original offsets; only differing runs are literal.
    if len(old) == len(new):
        result = []
        p = 0
        while p < len(new):
            equal = old[p] == new[p]
            q = p + 1
            while q < len(new) and (old[q] == new[q]) == equal:
                q += 1
            result.append(['copy', p, q-p] if equal else ['literal', new[p:q].hex()])
            p = q
        return result
    # Variable-length font archive: indexed stock blocks with bounded candidate search.
    # Copy as much unchanged data as possible, emitting only unmatched target runs.
    width = 24
    index = {}
    for i in range(0, len(old)-width+1, 8):
        key = old[i:i+width]
        hits = index.setdefault(key, [])
        if len(hits) < 16:
            hits.append(i)
    result, pending = [], bytearray()
    p = 0
    while p < len(new):
        best = (0, 0)
        for offset in index.get(new[p:p+width], ()):
            n = width
            limit = min(len(old)-offset, len(new)-p)
            while n+64 <= limit and old[offset+n:offset+n+64] == new[p+n:p+n+64]:
                n += 64
            while n < limit and old[offset+n] == new[p+n]:
                n += 1
            if n > best[1]:
                best = (offset, n)
        offset, n = best
        if n:
            if pending:
                result.append(['literal', pending.hex()]); pending.clear()
            result.append(['copy', offset, n]); p += n
        else:
            pending.append(new[p]); p += 1
    if pending:
        result.append(['literal', pending.hex()])
    return result


def build(stock, target, output):
    names = [*CORE, *('FLICS/'+p.name for p in sorted((target/'FLICS').glob('*.IFF')))]
    if len(names) != 75:
        raise ValueError('Expected three core resources and 72 IFF files')
    doc = {'format': 'NOREGRET_STOCK_ONLY_V1', 'stock': {}, 'target': {}, 'delta': {}}
    for name in names:
        a, b = (stock/name).read_bytes(), (target/name).read_bytes()
        doc['stock'][name] = fingerprint(a)
        doc['target'][name] = fingerprint(b)
        if name in CORE:
            ops = operations(a, b)
            assert apply_delta(a, ops, fingerprint(b)) == b
            doc['delta'][name] = ops
    output.write_text(json.dumps(doc, ensure_ascii=False, separators=(',', ':'))+'\n', encoding='utf-8')
    print('Generated', output, 'bytes:', output.stat().st_size)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('stock', type=Path); p.add_argument('target', type=Path)
    p.add_argument('--output', type=Path, default=ROOT/'data'/'patch.json')
    a = p.parse_args(); build(a.stock, a.target, a.output)

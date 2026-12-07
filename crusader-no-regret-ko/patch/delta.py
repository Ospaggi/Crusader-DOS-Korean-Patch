"""Small, bounded binary copy/literal delta. No executable dependencies."""
import hashlib


def fingerprint(raw):
    return {'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}


def apply_delta(original, operations, expected):
    out = bytearray()
    for op in operations:
        if not isinstance(op, list) or not op:
            raise ValueError('Invalid delta operation')
        if op[0] == 'copy' and len(op) == 3:
            offset, count = op[1:]
            if type(offset) is not int or type(count) is not int or offset < 0 or count <= 0 or offset + count > len(original):
                raise ValueError('Delta copy outside source')
            data = original[offset:offset + count]
        elif op[0] == 'literal' and len(op) == 2 and isinstance(op[1], str):
            data = bytes.fromhex(op[1])
            if not data:
                raise ValueError('Empty delta literal')
        else:
            raise ValueError('Unknown delta operation')
        if len(out) + len(data) > expected['size']:
            raise ValueError('Delta exceeds target size')
        out.extend(data)
    result = bytes(out)
    if fingerprint(result) != expected:
        raise ValueError('Delta target fingerprint mismatch')
    return result

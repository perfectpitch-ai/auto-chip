"""Common wire vocabulary and strict validation for the versioned Harness interfaces.

No imports from the runtime or workflow. Only keywords used in contract.schema.json
are supported. The protocol has no floating point fields. Artifact bytes stay opaque.
"""
import json
from pathlib import Path
import re


FRAME_LIMIT = 1024 * 1024


class ProtocolError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate key')
    return result


def _reject_constant(token):
    raise ValueError('invalid constant')


def dumps(value):
    try:
        data = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))
        data.encode('utf-8')  # Reject unpaired surrogates including escaped input.
        return data
    except (UnicodeError, ValueError, TypeError, RecursionError) as exc:
        raise ProtocolError('INVALID', 'Cannot encode JSON') from exc


def loads(data):
    try:
        if isinstance(data, bytes):
            data = data.decode('utf-8')
        value = json.loads(data, object_pairs_hook=_unique, parse_constant=_reject_constant)
        dumps(value)
        return value
    except (UnicodeError, ValueError, TypeError, RecursionError) as exc:
        raise ProtocolError('INVALID', 'Invalid JSON') from exc


_SCHEMA = loads(Path(__file__).with_name('contract.schema.json').read_bytes())
_DEFS = _SCHEMA['$defs']
METHODS = _DEFS['Failure']['properties']['op']['enum']
_KEYWORDS = {'$ref', 'oneOf', 'anyOf', 'type', 'const', 'enum', 'additionalProperties',
             'required', 'properties', 'minItems', 'items', 'uniqueItems', 'minLength',
             'pattern', 'maximum', 'minimum'}
_TYPES = {'integer': int, 'boolean': bool, 'array': list, 'object': dict,
          'string': str, 'null': type(None)}


def _matches(spec, value):
    if not _KEYWORDS.issuperset(spec):
        raise ProtocolError('INCOMPATIBLE', 'Unsupported contract keyword')
    if '$ref' in spec:
        return _matches(_DEFS[spec['$ref'].split('/')[-1]], value)
    if 'oneOf' in spec:
        return sum(_matches(option, value) for option in spec['oneOf']) == 1
    if 'anyOf' in spec:
        return any(_matches(option, value) for option in spec['anyOf'])
    if 'const' in spec:
        return type(value) is type(spec['const']) and value == spec['const']
    if 'enum' in spec:
        return value in spec['enum']
    if type(value) is not _TYPES[spec['type']]:
        return False
    if isinstance(value, dict):
        props = spec['properties']
        return (value.keys() >= set(spec['required']) and
                (spec['additionalProperties'] or value.keys() <= props.keys()) and
                all(_matches(props[k], v) for k, v in value.items() if k in props))
    if isinstance(value, list):
        return (len(value) >= spec.get('minItems', 0) and
                all(_matches(spec['items'], item) for item in value) and
                (not spec.get('uniqueItems') or len(set(value)) == len(value)))
    if isinstance(value, str):
        return len(value) >= spec.get('minLength', 0) and (
            'pattern' not in spec or re.fullmatch(spec['pattern'], value) is not None)
    if type(value) is int:
        return spec['minimum'] <= value <= spec['maximum']
    return True


def validate(name, value):
    if not _matches(_DEFS[name], value):
        raise ProtocolError('INVALID', 'Invalid ' + name)
    return value


def validate_bundle(bundle):
    """Enforce the canonical, non-overlapping logical paths used for materialization."""
    validate('Bundle', bundle)
    tree = {}
    last = None
    for row in bundle['files']:
        area, name = row['area'], row['name']
        parts = name.split('/')
        if '\\' in name or '\x00' in name or any(p in ('', '.', '..') for p in parts):
            raise ProtocolError('DENIED', 'Unauthorized bundle path')
        if last is not None and last >= (area, name):
            raise ProtocolError('INVALID', 'Duplicate or unsorted bundle entry')
        folder = tree.setdefault(area, {})
        for part in parts[:-1]:
            folder = folder.setdefault(part, {})
            if folder is None:
                raise ProtocolError('INVALID', 'File collides with directory')
        folder[parts[-1]] = None
        if row['ref'] != row['sha256']:
            raise ProtocolError('INVALID', 'Mismatched bundle digest')
        last = (area, name)
    return bundle

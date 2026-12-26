"""Private exchange tickets for channel.v1. Containers never see this directory."""
import hashlib
import os
import stat
import tempfile

from contracts import ProtocolError, dumps, validate


def _ticket(key, n):
    if type(n) is not int or not 1 <= n <= 128:
        raise ProtocolError('INVALID', 'Invalid channel sequence')
    raw = dumps(validate('JobKey', key)).encode()
    return hashlib.sha256(raw).hexdigest() + '-' + str(n)


def _verify(path, raw):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), 'rb') as src:
        info = os.fstat(src.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_size != len(raw) or src.read() != raw):
            raise ProtocolError('KEY_CONFLICT', 'Channel ticket content mismatch')


def post(home, key, n, request):
    path = home/'in'/('req-' + _ticket(key, n))
    raw = dumps(request).encode()
    if len(raw) > 65536 or path.parent.is_symlink():
        raise ProtocolError('DENIED', 'Invalid request ticket')
    if path.exists():
        _verify(path, raw)
    else:
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as dst:
                dst.write(raw)
                dst.flush()
                os.fsync(dst.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return hashlib.sha256(raw).hexdigest()


def confirm(home, key, n, reply):
    path = home/'out'/('reply-' + _ticket(key, n))
    if path.parent.is_symlink():
        raise ProtocolError('DENIED', 'Invalid reply ticket')
    _verify(path, reply)

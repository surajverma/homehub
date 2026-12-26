"""Faster page loads: compressed responses and long browser caching for static files.

HomeHub usually runs on plain http at home, where browsers accept gzip but not brotli or zstd,
so gzip from the standard library is all it needs.
"""
import gzip
import threading
from collections import OrderedDict

from flask import request

# Smaller responses gain nothing
_MIN_BYTES = 1024
_COMPRESSIBLE = {
    'text/html', 'text/css', 'text/plain', 'text/csv', 'text/calendar', 'text/javascript',
    'application/javascript', 'application/json', 'application/manifest+json', 'image/svg+xml',
}
# Compressed static files are kept in memory, newest use last
_STATIC_KEEP = 64
_static_lock = threading.Lock()
_static_cache = OrderedDict()

_ONE_YEAR = 365 * 24 * 60 * 60


def _accepts_gzip() -> bool:
    return request.accept_encodings['gzip'] > 0


def _compressed_static(key, data: bytes) -> bytes:
    with _static_lock:
        if key in _static_cache:
            _static_cache.move_to_end(key)
            return _static_cache[key]
    packed = gzip.compress(data, 9)
    with _static_lock:
        _static_cache[key] = packed
        while len(_static_cache) > _STATIC_KEEP:
            _static_cache.popitem(last=False)
    return packed


def cache_static(response):
    """A static URL with ?v= names one version of a file (asset_url, scripts/copy-vendor.mjs), so it never changes."""
    if request.endpoint == 'static' and request.args.get('v') and response.status_code in (200, 206, 304):
        response.headers['Cache-Control'] = f'public, max-age={_ONE_YEAR}, immutable'
    return response


def compress(response):
    if response.mimetype not in _COMPRESSIBLE:
        return response
    response.vary.add('Accept-Encoding')
    is_static = request.endpoint == 'static'
    if (response.status_code != 200 or request.method == 'HEAD' or 'Content-Encoding' in response.headers
            or 'Content-Range' in response.headers or not _accepts_gzip()
            # Downloads and other files are streamed from disk; only the app's own static files are read whole
            or (response.is_streamed and not is_static)):
        return response
    if response.content_length is not None and response.content_length < _MIN_BYTES:
        return response
    etag, _weak = response.get_etag()
    response.direct_passthrough = False
    data = response.get_data()
    if len(data) < _MIN_BYTES:
        return response
    packed = _compressed_static((request.path, etag), data) if is_static and etag else gzip.compress(data, 5)
    response.set_data(packed)
    response.headers['Content-Encoding'] = 'gzip'
    response.headers.pop('Accept-Ranges', None)
    if etag:
        # Same content in another form: a weak tag still matches when the browser asks "has it changed?"
        response.set_etag(etag, weak=True)
    return response


def init_app(app):
    # Functions registered last run first: the caching header is set after compressing
    app.after_request(cache_static)
    app.after_request(compress)

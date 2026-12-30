"""Compression and browser caching (app/web_speed.py)."""
import gzip
import os

import pytest

from app import create_app, web_speed


@pytest.fixture
def client(tmp_path):
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite://', 'SECRET_KEY': 'test'})
    app.static_folder = str(tmp_path)
    (tmp_path / 'big.css').write_text('a { color: red; }\n' * 500)
    (tmp_path / 'small.css').write_text('a { color: red; }\n')
    (tmp_path / 'photo.png').write_bytes(os.urandom(5000))
    return app.test_client()


GZIP = {'Accept-Encoding': 'gzip, deflate'}


def test_pages_are_compressed_only_for_browsers_that_ask(client):
    plain = client.get('/shopping', headers={'Accept-Encoding': 'identity'})
    packed = client.get('/shopping', headers=GZIP)
    assert 'Content-Encoding' not in plain.headers
    assert packed.headers['Content-Encoding'] == 'gzip'
    assert 'Accept-Encoding' in plain.headers['Vary'] and 'Accept-Encoding' in packed.headers['Vary']
    assert gzip.decompress(packed.data) == plain.data
    assert int(packed.headers['Content-Length']) == len(packed.data) < len(plain.data) / 2


def test_refused_gzip_is_respected(client):
    assert 'Content-Encoding' not in client.get('/shopping', headers={'Accept-Encoding': 'gzip;q=0'}).headers


def test_static_file_is_compressed_and_still_answers_not_modified(client):
    first = client.get('/static/big.css?v=1', headers=GZIP)
    assert gzip.decompress(first.data) == b'a { color: red; }\n' * 500
    again = client.get('/static/big.css?v=1', headers={**GZIP, 'If-None-Match': first.headers['ETag']})
    assert again.status_code == 304 and again.data == b''


def test_a_changed_static_file_is_not_served_from_memory(client, tmp_path):
    client.get('/static/big.css', headers=GZIP)
    (tmp_path / 'big.css').write_text('b { color: blue; }\n' * 400)
    assert gzip.decompress(client.get('/static/big.css', headers=GZIP).data).startswith(b'b {')


def test_compressed_files_kept_in_memory_are_limited(client, tmp_path, monkeypatch):
    monkeypatch.setattr(web_speed, '_STATIC_KEEP', 2)
    for n in range(4):
        (tmp_path / f'{n}.css').write_text(f'.c{n} {{ color: red; }}\n' * 200)
        client.get(f'/static/{n}.css', headers=GZIP)
    assert len(web_speed._static_cache) == 2


def test_small_files_and_pictures_are_left_alone(client):
    assert 'Content-Encoding' not in client.get('/static/small.css', headers=GZIP).headers
    assert 'Content-Encoding' not in client.get('/static/photo.png', headers=GZIP).headers


def test_only_versioned_static_files_are_kept_for_good(client):
    assert 'immutable' in client.get('/static/big.css?v=5').headers['Cache-Control']
    assert 'immutable' not in client.get('/static/big.css').headers.get('Cache-Control', '')
    assert 'immutable' not in client.get('/shopping?v=5').headers.get('Cache-Control', '')
    assert 'immutable' not in client.get('/static/missing.css?v=5').headers.get('Cache-Control', '')


def test_part_of_a_file_is_sent_as_is(client):
    part = client.get('/static/big.css', headers={**GZIP, 'Range': 'bytes=0-9'})
    assert part.status_code == 206 and 'Content-Encoding' not in part.headers and part.data == b'a { color:'

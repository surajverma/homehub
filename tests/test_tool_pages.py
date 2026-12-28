"""Short links, QR codes, media downloads and files: what is stored sanitised must still work as it was typed."""
import pytest

from api_support import Home
from app import db
from app.blueprints import media_pdfs
from app.models import Media, QRCode, ShortURL

HTMX = {'HX-Request': 'true', 'HX-Request-Type': 'partial'}


@pytest.fixture()
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


def test_short_link_keeps_every_parameter(home):
    url = 'https://example.com/search?q=1&page=2'
    home.client.post('/shorten', data={'creator': 'Dad', 'original_url': url})
    with home.ctx():
        code = ShortURL.query.one().short_code
    assert home.client.get(f'/s/{code}').headers['Location'] == url


def test_short_link_to_another_scheme_is_refused(home):
    home.client.post('/shorten', data={'creator': 'Dad', 'original_url': 'javascript:alert(1)'})
    with home.ctx():
        assert ShortURL.query.count() == 0
        # A row that got in some other way is not followed either, however it is written
        db.session.add(ShortURL(original_url='javascript&#58;alert(1)', short_code='bad', creator='Dad'))
        db.session.commit()
    assert home.client.get('/s/bad').headers['Location'] == '/shorten'


@pytest.mark.parametrize('typed, encoded', [
    ('https://example.com/?a=1&b=2', 'https://example.com/?a=1&b=2'),
    ('ssid:home pass:a&b;c type:wpa', r'WIFI:T:WPA;S:home;P:a&b\;c;H:false;;'),
])
def test_qr_code_holds_what_was_typed(home, monkeypatch, typed, encoded):
    from app.blueprints import qr
    made = []
    make = qr.qrcode.make
    monkeypatch.setattr(qr.qrcode, 'make', lambda text: made.append(text) or make(text))
    resp = home.client.post('/qr', data={'creator': 'Dad', 'qrtext': typed})
    with home.ctx():
        rec = QRCode.query.one()
    assert resp.headers['Location'] == f'/qr?show={rec.id}'
    assert home.client.get(f'/qr/image/{rec.id}.png').status_code == 200
    assert made == [encoded]


def download(home, monkeypatch, **data):
    """The yt-dlp command a download would run."""
    commands = []

    class NoThread:
        def __init__(self, target, args, daemon):
            commands.append(args[-1])

        def start(self):
            pass

    monkeypatch.setattr(media_pdfs, 'Thread', NoThread)
    monkeypatch.setattr(media_pdfs, 'is_url_safe_for_fetch', lambda url: True)
    monkeypatch.setattr(media_pdfs, 'is_supported_site', lambda url: True)
    home.client.post('/media', data={'creator': 'Dad', **data})
    return commands[0]


def test_download_uses_the_link_and_quality_that_were_chosen(home, monkeypatch):
    command = download(home, monkeypatch, url='https://example.com/watch?v=1&t=5', format='mp4', quality='720')
    assert command[-1] == 'https://example.com/watch?v=1&t=5'
    assert '[height<=720]' in command[command.index('-f') + 1]


def test_download_ignores_a_made_up_quality(home, monkeypatch):
    command = download(home, monkeypatch, url='https://example.com/v', format='mp4', quality='--exec rm')
    assert command[command.index('-f') + 1] == media_pdfs.BEST_FORMAT


def test_media_list_asks_again_only_while_something_downloads(home):
    with home.ctx():
        db.session.add(Media(title='Clip', url='https://example.com/v', creator='Dad', filepath='', status='pending', progress='45%'))
        db.session.commit()
    body = home.client.get('/media').get_data(as_text=True)
    assert 'Downloading, 45%' in body and 'hx-trigger="every 3s"' in body
    with home.ctx():
        media = Media.query.one()
        media.status, media.filepath = 'done', 'media_1.mp4'
        db.session.commit()
    body = home.client.get('/media').get_data(as_text=True)
    assert 'hx-trigger="every' not in body and 'href="/media/preview/media_1.mp4"' in body


def test_an_htmx_answer_never_puts_the_home_page_inside_an_admin_page(home):
    """The session was locked while the page stayed open: the whole window goes to Home."""
    from app import admin
    with home.ctx():
        admin.set_admin_password('secret-password')
    for path in ('/admin/backups/create', '/admin/api/create'):
        resp = home.app.test_client().post(path, data={'user': 'Administrator'}, headers=HTMX)
        assert resp.status_code == 200 and resp.headers['HX-Redirect'] == '/' and resp.data == b''

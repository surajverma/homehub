"""The app icon: in the browser tab, on a phone's home screen and beside the household's name."""
import re
import struct

import pytest

from api_support import Home


@pytest.fixture
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


def png(data):
    """(width, height, has transparency) of a PNG."""
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    width, height, _, colour_type = struct.unpack('>IIBB', data[16:26])
    return width, height, colour_type in (4, 6)


def test_the_icons_of_the_installed_app(home):
    icons = home.client.get('/manifest.webmanifest').get_json(force=True)['icons']
    assert [i['purpose'] for i in icons] == ['any', 'any', 'any', 'maskable']
    for icon in icons:
        resp = home.client.get(icon['src'])
        assert resp.status_code == 200 and resp.mimetype == icon['type']
        # A new address for each version, so an update is not hidden by a copy the browser kept
        assert '?v=' in icon['src']
        if icon['type'] == 'image/png':
            width, height, transparent = png(resp.data)
            assert f'{width}x{height}' == icon['sizes']
            # Android fills what a maskable icon leaves open with a colour of its own
            assert not (transparent and icon['purpose'] == 'maskable')


def test_the_icons_of_a_page(home):
    html = home.client.get('/').text
    links = re.findall(r'<link rel="(icon|apple-touch-icon)"[^>]* href="([^"]+)"', html)
    assert [re.sub(r'\?v=\d+$', '', href) for _, href in links] == [
        '/static/icons/favicon.ico', '/static/icons/favicon.svg', '/static/icons/apple-touch-icon.png']
    answers = [home.client.get(href) for _, href in links]
    assert all(resp.status_code == 200 for resp in answers) and all('?v=' in href for _, href in links)
    # iOS rounds the corners itself, and shows transparent ones black
    assert png(answers[-1].data) == (180, 180, False)
    assert 'class="brand-logo" aria-hidden="true"><svg' in html


def test_an_install_with_a_site_password_has_icons_too(tmp_path, monkeypatch):
    """The login page shows them, and the browser sends its login when it asks for the manifest."""
    home = Home(tmp_path, monkeypatch, password='a-long-password')
    html = home.client.get('/login').text
    assert '<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">' in html
    assert all(home.client.get(href).status_code == 200 for href in re.findall(r'href="(/static/icons/[^"]+)"', html))

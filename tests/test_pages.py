"""How pages answer htmx, and where a change sends the browser (app/pages.py)."""
import json

import pytest

from app import create_app
from app.models import Chore, ExpiryItem, Note, Recipe, ShoppingItem, db
from app.pages import day_name, stored_tags, tag_hue
from test_i18n import make_client

HTMX = {'HX-Request': 'true', 'HX-Request-Type': 'partial'}


@pytest.fixture
def client():
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite://', 'SECRET_KEY': 'test'})
    return app.test_client()


def rows(client, model):
    with client.application.app_context():
        return db.session.execute(db.select(model)).scalars().all()


@pytest.mark.parametrize('path', ['/shopping', '/chores', '/notes', '/expiry', '/recipes'])
def test_htmx_gets_the_content_without_the_frame(client, path):
    whole = client.get(path)
    part = client.get(path, headers=HTMX)
    assert 'id="sidebar"' in whole.text and 'id="page"' in whole.text
    assert 'id="page"' in part.text and 'id="sidebar"' not in part.text and '<html' not in part.text
    # One address, two answers: a cache must never mix them up
    assert 'HX-Request' in whole.headers['Vary'] and 'HX-Request' in part.headers['Vary']
    assert part.headers['Cache-Control'] == 'no-store'


def test_going_back_gets_the_whole_page(client):
    page = client.get('/shopping', headers={**HTMX, 'HX-History-Restore-Request': 'true'})
    assert 'id="sidebar"' in page.text


def test_an_update_without_a_login_opens_the_login_page(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch, None)
    answer = client.get('/shopping', headers=HTMX)
    assert answer.headers['HX-Redirect'].endswith('/login') and 'id="page"' not in answer.text
    answer = client.post('/shopping', data={'item': 'Milk', 'creator': 'Mom'}, headers=HTMX)
    assert answer.headers['HX-Redirect'].endswith('/login')
    assert rows(client, ShoppingItem) == []


@pytest.mark.parametrize('header', ['HX-Current-URL', 'Referer'])
@pytest.mark.parametrize('source, expected', [
    ('http://localhost/shopping?tag=Dairy&tag=Fresh', '/shopping?tag=Dairy&tag=Fresh'),
    ('http://localhost/shopping?tag=Dairy&next=http://evil.example', '/shopping?tag=Dairy'),
    ('http://localhost/chores?tag=Dairy', '/shopping'),
    ('http://evil.example/shopping?tag=x%0d%0aSet-Cookie:a', '/shopping?tag=x%0D%0ASet-Cookie:a'),
    ('http://evil.example//evil.example', '/shopping'),
    ('javascript:alert(1)', '/shopping'),
])
def test_a_change_returns_to_the_same_view_of_the_same_page(client, header, source, expected):
    answer = client.post('/shopping', data={'item': 'Milk', 'creator': 'Mom'}, headers={header: source})
    assert answer.headers['Location'] == expected
    assert 'Set-Cookie:a' not in answer.headers.getlist('Set-Cookie')


@pytest.mark.parametrize('value', ['0', '-3', 'abc', '99999999999999999999'])
@pytest.mark.parametrize('path, name', [('/shopping', 'show'), ('/shopping', 'edit'), ('/recipes', 'open'), ('/expiry', 'edit')])
def test_odd_numbers_in_the_address_are_ignored(client, path, name, value):
    assert client.get(f'{path}?{name}={value}').status_code == 200


EDITS = [
    (ShoppingItem, {'item': 'Milk', 'tags': '[]'}, '/shopping/edit/1', {'item': 'Eggs'}, 'item'),
    (ExpiryItem, {'name': 'Milk'}, '/expiry/edit/1', {'name': 'Eggs', 'expiry_date': '2030-01-01'}, 'name'),
]


@pytest.mark.parametrize('model, stored, url, change, field', EDITS)
def test_only_the_owner_or_the_admin_edits(client, model, stored, url, change, field):
    from datetime import date
    if model is ExpiryItem:
        stored = {**stored, 'expiry_date': date(2030, 1, 1)}
    with client.application.app_context():
        db.session.add(model(creator='Mom', **stored))
        db.session.commit()
    for user in ('Dad', '', None):
        client.post(url, data={**change, **({} if user is None else {'user': user})}, headers=HTMX)
        assert getattr(rows(client, model)[0], field) == 'Milk', user
    client.post(url, data={**change, 'user': 'Mom'}, headers=HTMX)
    row = rows(client, model)[0]
    assert (getattr(row, field), row.creator) == ('Eggs', 'Mom')


def test_what_people_type_stays_text(client):
    """Attributes htmx would act on, in every field of the lists."""
    nasty = '"><b hx-get="/x" hx-trigger="load">x</b><img src=x onerror=alert(1)>'
    client.post('/shopping', data={'item': nasty, 'creator': nasty, 'tags': json.dumps([nasty])})
    client.post('/chores', data={'description': nasty, 'creator': nasty, 'tags': json.dumps([nasty])})
    client.post('/notes', data={'content': nasty, 'creator': nasty})
    client.post('/expiry', data={'name': nasty, 'expiry_date': '2030-01-01', 'creator': nasty})
    client.post('/recipes', data={'title': nasty, 'ingredients': nasty, 'instructions': nasty, 'creator': nasty})
    assert [len(rows(client, m)) for m in (ShoppingItem, Chore, Note, ExpiryItem, Recipe)] == [1] * 5
    for path in ('/shopping?edit=1', '/shopping', '/chores?edit=1', '/chores', '/notes', '/notes?edit=1',
                 '/expiry', '/expiry?edit=1', '/recipes', '/recipes?open=1', '/trash'):
        for headers in ({}, HTMX):
            page = client.get(path, headers=headers).text
            assert 'hx-get="/x"' not in page and '<img src=x' not in page, path


def test_typed_ampersands_are_shown_as_typed(client):
    client.post('/shopping', data={'item': 'Fish & chips', 'creator': 'Mom'})
    page = client.get('/shopping').text
    assert 'Fish &amp; chips' in page and '&amp;amp;' not in page


def test_tags_read_from_old_or_broken_data():
    assert stored_tags('["a", "", 3, "b"]') == ['a', 'b']
    for raw in (None, '', 'x', '{}', '3'):
        assert stored_tags(raw) == []
    assert tag_hue('Dairy') == tag_hue('Dairy') and 0 <= tag_hue('दूध 🥛') < 360


def test_day_names(client):
    from datetime import date
    with client.application.test_request_context():
        today = date(2026, 12, 26)
        assert [day_name(d, today) for d in (date(2026, 12, 25), today, date(2026, 12, 27))] == ['Yesterday', 'Today', 'Tomorrow']
        assert day_name(date(2026, 12, 29), today) == 'Tue, Dec 29'
        assert '2027' in day_name(date(2027, 1, 2), today)

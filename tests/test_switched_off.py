"""Features that are off in config.yml: their pages and actions answer "not found", and their data stays."""
import re

import pytest

from api_support import Home
from app import pages
from app.models import Note, Reminder, ShortURL, db

# Pages that belong to no feature: the household's own, the admin's, and what every page uses
SHARED = {'/', '/admin', '/healthz', '/login', '/logout', '/manifest.webmanifest', '/notice', '/quick-add', '/s', '/search', '/setup', '/sw.js',
          '/trash', '/undo', '/api/weather'}


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch)
    home.set(feature_toggles={feature: True for feature in pages.FEATURE_PATHS})
    return home


def routes(home):
    return [rule for rule in home.app.url_map.iter_rules() if rule.endpoint.startswith('main.')]


def address(rule):
    return re.sub(r'<int[^>]*>', '1', re.sub(r'<(?!int)[^>]*>', 'abc', rule.rule))


def test_every_page_belongs_to_a_feature_or_is_shared_on_purpose(home):
    first = lambda rule: '/'.join(rule.rule.split('/')[:3 if rule.rule.startswith('/api/') else 2])
    assert {first(r) for r in routes(home) if pages.feature_of(r.rule) is None} == SHARED


def test_everything_of_a_feature_that_is_off_is_not_found(home):
    home.set(feature_toggles={feature: False for feature in pages.FEATURE_PATHS})
    checked = 0
    for rule in routes(home):
        if pages.feature_of(rule.rule):
            for method in rule.methods - {'OPTIONS'}:
                resp = home.client.open(address(rule), method=method, data={'user': 'Administrator'})
                assert resp.status_code == 404, (method, rule.rule)
                checked += 1
    assert checked > 80
    html = home.client.get('/').text
    assert 'href="/calendar' not in html and 'id="homeCalendar"' not in html and 'id="whoIsHome"' not in html
    assert 'add=reminder' not in html
    for page in ('/trash', '/trash?module=notes', '/?add=reminder', '/?add=notice'):
        assert home.client.get(page).status_code == 200


@pytest.mark.parametrize('feature', sorted(pages.FEATURE_PATHS))
def test_one_feature_off_leaves_the_others_and_home_alone(home, feature):
    home.toggle(feature, False)
    for rule in routes(home):
        owner = pages.feature_of(rule.rule)
        if owner and 'GET' in rule.methods and '<' not in rule.rule and rule.rule != '/calendar.ics':
            assert (home.client.get(rule.rule).status_code == 404) == (owner == feature), rule.rule
    html = home.client.get('/').text
    for path in pages.FEATURE_PATHS[feature]:
        assert f'"{path}' not in html


def test_a_missing_line_counts_as_in_the_menu(home):
    home.set(feature_toggles={})
    for path, status in (('/calendar', 200), ('/expenses', 200), ('/notes', 404), ('/chores', 404), ('/media', 404)):
        assert home.client.get(path).status_code == status
    assert home.client.post('/whoishome', data={'name': 'Mom', 'status': 'Out'}).status_code == 302


def test_what_was_saved_comes_back(home):
    home.client.post('/notes', data={'content': 'Wifi code', 'creator': 'Mom'})
    home.toggle('notes', False)
    page = home.client.get('/notes')
    assert page.status_code == 404 and 'Wifi code' not in page.text and 'id="sidebar"' in page.text
    home.client.post('/notes', data={'content': 'Sneaked in', 'creator': 'Mom'})
    home.toggle('notes', True)
    assert 'Wifi code' in home.client.get('/notes').text
    with home.ctx():
        assert Note.query.count() == 1


def test_the_page_tells_the_admin_and_the_family_what_to_do(home):
    home.toggle('notes', False)
    html = home.client.get('/notes').text
    assert '<h1 class="page-title">This feature is switched off</h1>' in html and 'Page not found' not in html
    assert '<span class="admin-only">You can turn it on in config.yml. Everything saved in it is kept.</span>' in html
    assert 'Open settings' not in html
    assert '<span class="not-admin">Ask your admin to turn it on. Everything saved in it is kept.</span>' in html


def test_the_page_links_the_admin_to_the_settings(home):
    toggles = dict(home.config['feature_toggles'])
    toggles.pop('notes')
    home.set(feature_toggles=toggles)
    html = home.client.get('/notes').text
    assert '<span class="admin-only">You can turn it on in the settings. Everything saved in it is kept.</span>' in html
    assert '<a href="/admin/settings?user=Administrator#features" class="btn btn-primary admin-only">' in html


def test_a_shared_short_link_keeps_working(home):
    with home.ctx():
        db.session.add(ShortURL(original_url='https://example.com/x', short_code='abc123', creator='Mom'))
        db.session.commit()
    home.toggle('url_shortener', False)
    assert home.client.get('/s/abc123').location == 'https://example.com/x'
    assert home.client.post('/shorten', data={'original_url': 'https://example.com/y'}).status_code == 404


def test_reminders_leave_home_with_the_calendar(home):
    from datetime import date
    with home.ctx():
        db.session.add(Reminder(title='Dentist', creator='Mom', date=date.today()))
        db.session.commit()
    assert 'Dentist' in home.client.get('/').text
    home.toggle('calendar', False)
    assert 'Dentist' not in home.client.get('/').text
    home.client.post('/quick-add', data={'kind': 'reminder', 'text': 'Sneaked in', 'date': '2030-01-01', 'user': 'Mom'})
    with home.ctx():
        assert Reminder.query.count() == 1


def test_an_open_page_goes_home_with_a_message(home):
    home.toggle('chores', False)
    htmx = {'HX-Request': 'true', 'HX-Request-Type': 'partial'}
    assert home.client.post('/chores', headers=htmx).headers['HX-Redirect'] == '/'
    assert 'switched off' in home.client.get('/').text


def test_the_calendar_feed_and_a_visitor_without_the_password_learn_nothing(home):
    home.set(calendar_feed={'token': 'x' * 20})
    assert home.client.get('/calendar.ics?token=' + 'x' * 20).status_code == 200
    home.set(password='house')
    home.toggle('calendar', False)
    feed = home.client.get('/calendar.ics?token=' + 'x' * 20)
    assert feed.status_code == 404 and feed.text == home.client.get('/calendar.ics').text and 'Test Home' not in feed.text
    assert home.client.get('/calendar').location == '/login' == home.client.get('/notes').location

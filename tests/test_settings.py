"""Where a setting comes from (config.yml, saved in the app, default), the setup screen, and the settings page."""
import json
import os
import re
import sqlite3
import time
from datetime import date

import pytest
import yaml

from app import admin, backup, create_app, db, settings, settings_form
from app import config as config_module
from app.models import ExpenseEntry, Note

ADMIN_PASSWORD = 'admin-pass-1'
SITE_PASSWORD = 'site-pass-1'
SETUP = {'instance_name': 'The Smiths', 'language': 'en', 'member_name': ['Priya', 'Dad', ''],
         'admin_password': ADMIN_PASSWORD, 'admin_password_repeat': ADMIN_PASSWORD,
         'feature': ['notes', 'calendar', 'expense_tracker', 'who_is_home']}
FILE = {'instance_name': 'From the file', 'admin_name': 'Boss', 'admin_color': 'teal', 'password': SITE_PASSWORD,
        'family_members': ['Mom', {'name': 'Dad', 'color': '#7c3aed'}], 'language': 'en', 'max_upload_mb': 12,
        'feature_toggles': {'notes': True, 'chores': True, 'calendar': False, 'show_chores_on_homepage': False},
        'reminders': {'time_format': '24h', 'calendar_start_day': 1,
                      'categories': [{'key': 'gym', 'label': 'Gym', 'color': 'red'}]},
        'calendar_feed': {'token': 'a-long-secret-feed-token', 'alerts': False},
        'weather': {'enabled': True, 'latitude': 22.57, 'longitude': 88.36, 'units': 'imperial'},
        'theme': {'primary_color': '#0d9488', 'sidebar_background_color': '#111111', 'sidebar_link_color': 'rgba(1,2,3,0.5)'}}


# With the family in the file there is nothing left for the setup screen to ask
OURS = {'instance_name': 'Ours', 'family_members': ['Mom']}


class Install:
    """A HomeHub with its own folder: a database file, and a config.yml that can come and go."""

    def __init__(self, folder, monkeypatch):
        self.folder = folder
        self.path = folder / 'config.yml'
        monkeypatch.setattr(config_module, 'CONFIG_PATH', str(self.path))
        self._tick = 0

    def write(self, **values):
        self.path.write_text(yaml.safe_dump(values), encoding='utf-8')
        self._tick += 1
        os.utime(self.path, (time.time() + self._tick,) * 2)

    def start(self):
        """Start HomeHub, as after a restart: nothing in memory, a new browser."""
        config_module._cache.update(key=None, config=None)
        self.app = create_app({'TESTING': True, 'SECRET_KEY': 'test',
                               'SQLALCHEMY_DATABASE_URI': 'sqlite:///' + str(self.folder / 'app.db').replace(os.sep, '/')})
        self.client = self.app.test_client()
        return self

    def config(self):
        with self.app.app_context():
            return settings.load()

    def saved(self):
        with self.app.app_context():
            return settings.saved()

    def add_note(self):
        with self.app.app_context():
            db.session.add(Note(content='Something of ours', creator='Mom'))
            db.session.commit()

    def as_admin(self):
        """A browser of the admin."""
        with self.app.app_context():
            if not admin.admin_password_enabled():
                admin.set_admin_password(ADMIN_PASSWORD)
        client = self.app.test_client()
        client.post('/login', data={'password': SITE_PASSWORD})
        assert client.post('/admin/unlock', json={'password': ADMIN_PASSWORD}).get_json()['ok']
        return client

    def save(self, section, client=None, **values):
        return (client or self.as_admin()).post(f'/admin/settings/{section}', data={'user': 'Administrator', **values})

    def page(self, client=None):
        return (client or self.as_admin()).get('/admin/settings?user=Administrator').text


@pytest.fixture
def install(tmp_path, monkeypatch):
    return Install(tmp_path, monkeypatch)


@pytest.fixture
def ready(install):
    """An install that went through the setup screen."""
    install.start().client.post('/setup', data=SETUP)
    return install


# --- Which setting counts ---

def test_the_file_wins_then_what_was_saved_then_the_default(install):
    install.write(instance_name='File name', weather={'units': 'imperial', 'label': ''})
    install.start()
    with install.app.test_request_context():
        settings.change(lambda s: s.update(instance_name='Saved name', language='hi',
                                           weather={'units': 'metric', 'label': 'Kolkata'}))
    config = install.config()
    assert config['instance_name'] == 'File name' and config['language'] == 'hi'
    # Line by line inside a block; an empty line in the file leaves the setting open
    assert config['weather']['units'] == 'imperial' and config['weather']['label'] == 'Kolkata'
    assert config['weather']['view'] == 'compact'
    assert config['from_file'] == ['instance_name', 'weather.units']


def test_an_install_with_a_file_runs_as_before(install):
    """Upgrading: every setting of a config.yml means what it always did, and what it leaves out has the old default."""
    install.write(password='', feature_toggles={'notes': True}, family_members=['Mom'])
    config = install.start().config()
    assert config['feature_toggles'] == {'notes': True, 'who_is_home': True, 'personal_status': True}
    assert config['admin_name'] == 'Administrator' and config['language'] == 'en' and 'password_hash' not in config
    page = install.client.get('/').text
    assert 'href="/notes"' in page and 'href="/calendar"' in page and 'href="/recipes"' not in page
    assert install.saved() == {}


def test_a_change_of_the_file_counts_at_once(install):
    install.write(**{**OURS, 'instance_name': 'One'})
    install.start()
    assert 'One' in install.client.get('/').text
    install.write(**{**OURS, 'instance_name': 'Two'})
    assert '<span class="brand-name">Two</span>' in install.client.get('/').text


def test_a_broken_file_keeps_the_last_settings_and_the_password(install):
    install.write(password=SITE_PASSWORD)
    install.start()
    for broken in ('password: [unclosed', 'just some text'):
        install.path.write_text(broken, encoding='utf-8')
        assert install.client.get('/').location == '/login'


def example(uncommented=False):
    with open(os.path.join(config_module.BASE_DIR, 'config-example.yml'), encoding='utf-8') as f:
        text = f.read()
    # One # less turns a setting on, and leaves the explanation, which has two, a comment
    return re.sub(r'^#', '', text, flags=re.MULTILINE) if uncommented else text


def test_the_example_file_changes_nothing_as_it_is():
    assert yaml.safe_load(example()) is None


def test_the_example_file_has_every_setting():
    everything = yaml.safe_load(example(uncommented=True))
    assert set(everything) == {'instance_name', 'language', 'admin_name', 'admin_color', 'family_members', 'password',
                               'max_upload_mb', 'feature_toggles', 'reminders', 'calendar_feed', 'weather', 'theme'}
    with create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite://', 'SECRET_KEY': 'test'}).test_request_context():
        assert list(everything['theme']) and set(everything['theme']) == {line for line, _name in settings_form.theme_colours()}
        assert set(everything['feature_toggles']) == {name for name, *_rest in settings_form.features()}
    assert set(everything['weather']) == {'enabled', 'label', 'latitude', 'longitude', 'timezone', 'units', 'view'}
    assert set(everything['reminders']) == {'time_format', 'calendar_start_day', 'categories'}
    assert set(everything['calendar_feed']) == {'token', 'alerts'}


def test_the_example_file_can_be_used_whole(install):
    install.path.write_text(example(uncommented=True), encoding='utf-8')
    page = install.start().client.get('/')
    assert page.status_code == 200 and 'href="/recipes"' in page.text and 'href="/media"' not in page.text
    assert install.config()['family_members'] == ['Mom', 'Dad']


# --- Setup ---

@pytest.mark.parametrize('folder', [False, True])
def test_a_new_install_starts_with_the_setup_screen(install, folder):
    if folder:
        install.path.mkdir()  # what Docker leaves when compose.yml mentions a file that is not there
    install.start()
    assert install.client.get('/login').location == '/'
    for path in ('/', '/shopping', '/admin/settings', '/trash'):
        assert install.client.get(path).location == '/setup', path
    assert install.client.get('/healthz').get_json() == {'ok': True}
    assert install.client.get('/static/js/base/page.js').status_code == 200
    assert install.client.get('/api/v1/').status_code == 401
    assert install.client.get('/calendar.ics?token=x').status_code == 404
    page = install.client.get('/setup').text
    assert 'name="instance_name"' in page and 'name="site_password"' in page and 'id="sidebar"' not in page


def test_nothing_can_be_added_before_setup(install):
    install.start()
    assert install.client.post('/notes', data={'content': 'x', 'creator': 'Mom'}).location == '/setup'
    with install.app.app_context():
        assert Note.query.count() == 0


def test_setup_saves_everything_and_opens_the_dashboard(install):
    install.start()
    resp = install.client.post('/setup', data={**SETUP, 'site_password': SITE_PASSWORD, 'site_password_repeat': SITE_PASSWORD})
    assert resp.location == '/'
    home = install.client.get('/')
    assert home.status_code == 200 and 'The Smiths' in home.text and 'HomeHub is ready' in home.text
    assert 'href="/notes"' in home.text and 'href="/shopping"' not in home.text
    config = install.config()
    assert config['family_members'] == ['Priya', 'Dad'] and config['admin_name'] == 'Administrator'
    # Whoever set it up is the admin of this browser; anyone else has to log in
    assert install.client.get('/admin/settings?user=Administrator').status_code == 200
    other = install.app.test_client()
    assert other.get('/').location == '/login'
    assert 'Invalid password' in other.post('/login', data={'password': 'nope'}).text
    assert other.post('/login', data={'password': SITE_PASSWORD}).location == '/'
    # And after a restart too
    install.start()
    assert install.client.get('/').location == '/login'


def test_passwords_are_only_stored_as_hashes(install):
    install.start().client.post('/setup', data={**SETUP, 'site_password': SITE_PASSWORD, 'site_password_repeat': SITE_PASSWORD})
    with sqlite3.connect(install.folder / 'app.db') as conn:
        stored = json.dumps(conn.execute('SELECT * FROM app_setting').fetchall())
    assert SITE_PASSWORD not in stored and ADMIN_PASSWORD not in stored
    assert install.saved()['password_hash'].startswith('pbkdf2:sha256')


@pytest.mark.parametrize('change, message', [
    ({'instance_name': '  '}, 'Give your household a name'),
    ({'language': '../../etc'}, 'Choose one of the languages'),
    ({'member_name': ['', '']}, 'Add at least one family member'),
    ({'member_name': ['Priya', 'priya']}, 'in the list twice'),
    ({'member_name': ['admin']}, 'the name of the admin'),
    ({'member_name': ['Administrator']}, 'the name of the admin'),
    ({'member_name': ['<b>Bob</b>']}, 'cannot contain'),
    ({'member_name': ['x' * 41]}, 'too long'),
    ({'admin_password': '', 'admin_password_repeat': ''}, 'Choose an admin password'),
    ({'admin_password_repeat': 'other'}, 'not the same'),
    ({'admin_password': 'abc', 'admin_password_repeat': 'abc'}, 'at least 4 characters'),
    ({'site_password': 'abcd'}, 'not the same'),
])
def test_setup_says_what_is_wrong_and_saves_nothing(install, change, message):
    install.start()
    resp = install.client.post('/setup', data={**SETUP, **change})
    assert resp.status_code == 400
    assert message in re.search(r'id="setupError">(.*?)</p>', resp.text).group(1)
    # Typed text stays, typed passwords do not
    assert ADMIN_PASSWORD not in resp.text
    assert install.saved() == {} and install.client.get('/').location == '/setup'


def test_setup_works_only_once(ready):
    other = ready.app.test_client()
    assert other.get('/setup').location == '/'
    resp = other.post('/setup', data={**SETUP, 'instance_name': 'Taken over', 'admin_password': 'mine', 'admin_password_repeat': 'mine'})
    assert resp.location == '/'
    assert ready.config()['instance_name'] == 'The Smiths'
    assert other.post('/admin/unlock', json={'password': 'mine'}).status_code == 403


def test_two_people_at_the_setup_screen_at_once(install):
    install.start()
    with install.app.test_request_context():
        assert settings.finish_setup({'instance_name': 'First'}, 'first', None) is True
        assert settings.finish_setup({'instance_name': 'Second'}, 'second', None) is False
        assert settings.saved()['instance_name'] == 'First'
        assert admin.try_unlock('first', 'test')


def test_another_website_cannot_send_the_setup_form(install):
    install.start()
    resp = install.client.post('/setup', data=SETUP, headers={'Sec-Fetch-Site': 'cross-site'})
    assert resp.status_code == 403 and install.saved() == {}


def test_setup_asks_for_an_admin_password_that_was_set_on_the_server(install):
    install.start()
    with install.app.app_context():
        admin.set_admin_password('from-the-server')
    assert 'already set on the server' in install.client.get('/setup').text
    for _attempt in range(admin.MAX_FAILED_ATTEMPTS):
        assert 'Incorrect admin password' in install.client.post('/setup', data=SETUP).text
    right = {**SETUP, 'admin_password': 'from-the-server'}
    assert 'Too many attempts' in install.client.post('/setup', data=right).text
    admin._failed_attempts.clear()
    assert install.client.post('/setup', data=right).location == '/'
    with install.app.test_request_context():
        assert admin.try_unlock('from-the-server', 'test')


@pytest.mark.parametrize('text', ['', 'example'])
def test_a_file_that_sets_nothing_leaves_setup_as_it_is(install, text):
    install.path.write_text(example() if text else '', encoding='utf-8')
    install.start()
    assert install.client.get('/').location == '/setup'
    page = install.client.get('/setup').text
    assert 'What config.yml already sets' not in page and 'name="instance_name"' in page and ' disabled' not in page
    assert install.client.post('/setup', data=SETUP).location == '/'
    assert install.client.get('/').status_code == 200
    # Taking the file away again changes nothing
    install.path.unlink()
    config = install.start().config()
    assert config['family_members'] == ['Priya', 'Dad'] and config['instance_name'] == 'The Smiths'
    assert install.client.get('/').status_code == 200


def test_a_file_that_lists_the_family_means_no_setup(install):
    install.write(**OURS)
    install.start()
    assert install.client.get('/').status_code == 200
    assert install.client.get('/setup').location == '/'
    assert install.client.post('/setup', data=SETUP).location == '/' and install.saved() == {}


def test_setup_does_not_ask_for_what_the_file_sets(install):
    install.write(instance_name='From the file', language='hi', admin_name='Boss', password=SITE_PASSWORD,
                  feature_toggles={'media_downloader': True, 'notes': False})
    client = install.start().client
    # The site password in the file is asked first, also for the setup screen itself
    for path in ('/', '/setup', '/notes'):
        assert client.get(path).location == '/login', path
    assert client.post('/setup', data=SETUP).location == '/login' and install.saved() == {}
    client.post('/login', data={'password': SITE_PASSWORD})
    assert client.get('/').location == '/setup'
    page = client.get('/setup').text
    assert 'lang="hi"' in page and 'Boss' in page
    for field in ('instance_name', 'language', 'site_password'):
        assert f'name="{field}"' not in page
    boxes = {name: rest for name, rest in re.findall(r'name="feature" value="(\w+)"([^>]*)>', page)}
    assert boxes['media_downloader'] == ' checked disabled' and boxes['notes'] == ' disabled' and boxes['chores'] == ' checked'
    resp = client.post('/setup', data={**SETUP, 'member_name': ['Priya', 'boss']})
    assert resp.status_code == 400 and install.saved() == {}
    # Whatever is sent for a setting of the file is not saved
    assert client.post('/setup', data={**SETUP, 'site_password': 'other-pass', 'site_password_repeat': 'other-pass'}).location == '/'
    assert client.get('/').status_code == 200
    saved = install.saved()
    assert set(saved) == {'family_members', 'feature_toggles', 'complete'}
    assert 'notes' not in saved['feature_toggles'] and saved['feature_toggles']['calendar'] is True
    assert install.app.test_client().get('/').location == '/login'
    # From now on it is an install like any other: without its file it stays locked
    install.path.unlink()
    assert install.start().client.get('/').status_code == 503


def test_a_file_that_is_taken_away_before_setup_is_not_missed(install):
    install.write(instance_name='Ours', password=SITE_PASSWORD)
    install.start().client.get('/')
    install.path.unlink()
    assert install.start().client.get('/').location == '/setup'


def test_an_install_with_data_never_sees_setup(install):
    """Up to 0.7, HomeHub without a config.yml ran on example names. Those installs go on as they were."""
    install.start().add_note()
    config = install.config()
    page = install.client.get('/')
    assert page.status_code == 200 and 'href="/recipes"' in page.text
    assert config['family_members'] == ['Mom', 'Dad', 'Dipanshu', 'Vivek', 'India'] and config['instance_name'] == 'My Home Hub'
    assert [c['key'] for c in config['reminders']['categories']] == ['health', 'bills', 'school', 'family']
    assert install.client.get('/setup').location == '/'
    # Every feature that was on in 0.7.1 still opens
    assert [name for name, on in config['feature_toggles'].items() if not on] == []
    assert [path for path in ('/media', '/pdfs', '/qr') if install.client.get(path).status_code != 200] == []


def test_the_first_change_of_such_an_install_keeps_the_rest(install):
    install.start().add_note()
    install.save('reminders', time_format='24h', calendar_start_day='monday')
    config = install.config()
    # All categories were removed and stay removed; features and names are as they were
    assert config['reminders'] == {'categories': [], 'time_format': '24h', 'calendar_start_day': 'monday'}
    assert config['feature_toggles']['recipes'] is True and len(config['family_members']) == 5


# --- The file goes missing ---

@pytest.mark.parametrize('restart', [False, True])
@pytest.mark.parametrize('folder', [False, True])
def test_homehub_stays_locked_when_the_file_with_the_password_is_gone(install, restart, folder):
    install.write(password=SITE_PASSWORD, instance_name='Ours')
    install.start().add_note()
    browser = install.client
    browser.post('/login', data={'password': SITE_PASSWORD})
    assert browser.get('/').status_code == 200
    install.path.unlink()
    if folder:
        install.path.mkdir()
    if restart:
        install.start()
    for client in (browser if not restart else install.client, install.app.test_client()):
        for path in ('/', '/notes', '/login', '/setup', '/admin/settings?user=Administrator', '/trash'):
            resp = client.get(path)
            assert resp.status_code == 503 and 'config.yml is missing' in resp.text and 'Something of ours' not in resp.text
        assert client.post('/setup', data=SETUP).status_code == 503
        assert client.post('/admin/unlock', json={'password': 'x'}).status_code == 503
        assert client.get('/api/v1/').get_json()['ok'] is False
        assert client.get('/calendar.ics?token=x').status_code == 404
        assert client.get('/healthz').status_code == 200
    # The file is back: everything as before
    if folder:
        install.path.rmdir()
    install.write(password=SITE_PASSWORD, instance_name='Ours')
    assert install.app.test_client().get('/').location == '/login'


def test_a_password_added_to_the_file_later_counts_too(install):
    install.write(**OURS)
    install.start()
    install.client.get('/')
    install.write(**OURS, password=SITE_PASSWORD)
    install.client.get('/')
    install.path.unlink()
    assert install.client.get('/').status_code == 503


def test_a_password_taken_out_of_the_file_does_not_lock(install):
    install.write(**OURS, password=SITE_PASSWORD)
    install.start()
    install.write(**OURS, password='')
    assert install.client.get('/').status_code == 200
    install.path.unlink()
    assert install.client.get('/').status_code == 200


def test_a_lost_file_without_a_password_never_shows_setup(install):
    install.write(**OURS)
    install.start()
    install.path.unlink()
    install.start()
    assert install.client.get('/').status_code == 200
    assert install.client.get('/setup').location == '/'
    assert 'config.yml is missing' in install.page()


def test_a_password_saved_in_the_app_outlives_the_file(install):
    install.write(**OURS)
    install.start()
    install.save('site-password', site_password=SITE_PASSWORD, site_password_repeat=SITE_PASSWORD)
    install.path.unlink()
    assert install.start().client.get('/').location == '/login'


def test_a_file_that_goes_right_after_setup_still_locks(install):
    """Not one page was opened between the setup screen and the restart."""
    install.write(password=SITE_PASSWORD)
    install.start().client.post('/login', data={'password': SITE_PASSWORD})
    assert install.client.post('/setup', data=SETUP).location == '/'
    install.path.unlink()
    assert install.start().client.get('/').status_code == 503
    install.write(password=SITE_PASSWORD)
    assert install.app.test_client().get('/').location == '/login'


# --- Who stays signed in when the site password changes ---

NEW_PASSWORD = 'site-pass-2'


def signed_in(install, password=SITE_PASSWORD):
    client = install.app.test_client()
    assert client.post('/login', data={'password': password}).location == '/'
    assert client.get('/').status_code == 200
    return client


def is_in(client):
    return client.get('/').status_code == 200


def set_site_password(install, client, password):
    data = {'site_password': password, 'site_password_repeat': password} if password else {'remove': '1'}
    assert install.save('site-password', client, **data).status_code == 302


@pytest.fixture
def protected(ready):
    set_site_password(ready, ready.client, SITE_PASSWORD)
    return ready


def test_a_new_site_password_signs_every_other_browser_out(protected):
    one, two = protected.client, signed_in(protected)
    assert is_in(one)
    set_site_password(protected, one, NEW_PASSWORD)
    assert is_in(one) and two.get('/').location == '/login'
    assert two.get('/notes', headers={'HX-Request': 'true'}).headers['HX-Redirect'] == '/login'
    assert not is_in(two)
    two.post('/login', data={'password': SITE_PASSWORD})
    assert not is_in(two)
    two.post('/login', data={'password': NEW_PASSWORD})
    assert is_in(one) and is_in(two)
    protected.start()
    assert not is_in(protected.client) and is_in(signed_in(protected, NEW_PASSWORD))


def test_a_login_does_not_count_again_after_the_password_was_removed(protected):
    one, two = protected.client, signed_in(protected)
    set_site_password(protected, one, None)
    assert is_in(one) and is_in(two) and is_in(protected.app.test_client())
    # Even the same password again is a new one
    set_site_password(protected, one, SITE_PASSWORD)
    assert is_in(one) and not is_in(two)


@pytest.mark.parametrize('in_file', [True, False])
def test_an_upgrade_signs_nobody_out(protected, in_file):
    """Sessions from before hold True, and there is no note about the password yet."""
    if in_file:
        protected.write(**OURS, password=SITE_PASSWORD)
    with protected.app.app_context():
        db.session.execute(db.text("DELETE FROM app_setting WHERE key = 'site_login'"))
        db.session.commit()
    protected.start()
    clients = [protected.app.test_client() for _ in range(2)]
    for client in clients:
        with client.session_transaction() as sess:
            sess['authed'] = True
        assert is_in(client)
    assert is_in(signed_in(protected))
    # A restart reads config.yml again, which makes another hash of the same password
    cookie = clients[0].get_cookie('session').value
    protected.start().client.set_cookie('session', cookie)
    assert is_in(protected.client)
    if in_file:
        protected.write(**OURS, password=SITE_PASSWORD, language='hi')
        assert is_in(protected.client)
        protected.write(**OURS, password=NEW_PASSWORD)
    else:
        set_site_password(protected, protected.as_admin(), NEW_PASSWORD)
    assert not is_in(protected.client) and is_in(signed_in(protected, NEW_PASSWORD))


def test_a_password_taken_out_of_the_file_and_put_back_needs_a_new_login(install):
    install.write(**OURS, password=SITE_PASSWORD)
    install.start()
    browser = signed_in(install)
    install.write(**OURS)
    assert is_in(browser) and is_in(install.app.test_client())
    install.write(**OURS, password=SITE_PASSWORD)
    assert not is_in(browser) and is_in(signed_in(install))


def test_a_file_that_is_missing_for_a_while_signs_nobody_out(install):
    install.write(**OURS, password=SITE_PASSWORD)
    install.start()
    browser = signed_in(install)
    install.path.unlink()
    assert browser.get('/').status_code == 503
    install.write(**OURS, password=SITE_PASSWORD)
    assert is_in(browser)


def test_moving_the_settings_signs_nobody_out(install):
    install.write(**OURS, password=SITE_PASSWORD)
    install.start()
    browser = signed_in(install)
    assert install.save('move', install.as_admin()).status_code == 302
    install.path.unlink()
    assert is_in(browser) and not is_in(install.app.test_client())


def test_a_request_from_before_the_change_does_not_undo_it(protected):
    """It still holds the earlier settings when it looks who is signed in."""
    before = protected.config()
    one, two = protected.client, signed_in(protected)
    set_site_password(protected, one, NEW_PASSWORD)
    with protected.app.app_context():
        settings.note_site_password(before)
    assert is_in(one) and not is_in(two)


def test_a_restore_does_not_bring_earlier_logins_back(protected, tmp_path, monkeypatch):
    real = backup.paths
    monkeypatch.setattr(backup, 'paths', lambda base_dir=None: {**real(str(tmp_path)), 'db': str(tmp_path / 'app.db')})
    old = signed_in(protected)
    path = backup.create_backup(parts=['database'])
    set_site_password(protected, protected.client, NEW_PASSWORD)
    now = signed_in(protected, NEW_PASSWORD)
    backup.restore_backup(path)
    protected.start()
    for client in (old, now):
        protected.client.set_cookie('session', client.get_cookie('session').value)
        assert not is_in(protected.client)
    # The backup's settings hold the password of then
    assert is_in(signed_in(protected))


# --- Move my settings ---

def test_moving_the_settings_changes_nothing_but_where_they_are(install):
    install.write(**FILE)
    install.start().add_note()
    before = install.config()
    client = install.as_admin()
    resp = client.post('/admin/settings/move', data={'user': 'Boss'})
    assert resp.location == '/admin/settings?user=Boss#file'
    page = client.get('/admin/settings?user=Boss').text
    assert 'mv config.yml config.yml.old' in page and 'Move my settings' not in page
    install.path.rename(install.folder / 'config.yml.old')
    after = install.start().config()
    for config in (before, after):
        for key in ('password_hash', 'has_file', 'from_file', 'complete', 'copied_from'):
            config.pop(key, None)
    assert after == before
    # The same site password, still needed
    assert install.client.get('/').location == '/login'
    assert install.client.post('/login', data={'password': SITE_PASSWORD}).location == '/'
    assert 'Set in config.yml' not in install.page()
    # From here on the page decides
    install.save('household', instance_name='Changed', language='en')
    assert install.config()['instance_name'] == 'Changed'


def test_the_move_can_be_done_again_after_the_file_changed(install):
    install.write(instance_name='One', family_members=['Mom'])
    install.start()
    client = install.as_admin()
    for name in ('One', 'Two'):
        install.write(instance_name=name, family_members=['Mom'])
        assert 'Move my settings' in install.page(client)
        client.post('/admin/settings/move', data={'user': 'Administrator'})
        assert install.saved()['instance_name'] == name and 'Move my settings' not in install.page(client)


def test_moving_keeps_what_was_saved_on_the_page(install):
    install.write(instance_name='File', family_members=['Mom'], weather={'units': 'imperial'})
    install.start()
    install.save('weather', enabled='1', label='Kolkata', units='metric', view='detailed')
    install.save('move')
    install.path.unlink()
    weather = install.start().config()['weather']
    assert (weather['label'], weather['units'], weather['view'], weather['enabled']) == ('Kolkata', 'imperial', 'detailed', True)


def test_moving_without_a_file_changes_nothing(ready):
    before = ready.saved()
    ready.save('move')
    assert ready.saved() == before


def test_dates_and_numbers_in_the_file_survive_the_move(install):
    install.path.write_text('instance_name: 2026-01-01\nfamily_members: [Mom]\n', encoding='utf-8')
    install.start()
    install.save('move')
    install.path.unlink()
    assert install.start().config()['instance_name'] == '2026-01-01'


# --- The settings page ---

POSTS = ['household', 'family', 'features', 'reminders', 'weather', 'uploads', 'colours', 'move', 'site-password',
         'admin-password', 'calendar-feed']


def test_the_page_needs_the_admin_password(install):
    install.write(**OURS)
    install.start()
    resp = install.client.get('/admin/settings?user=Administrator')
    assert resp.status_code == 403 and 'set-admin-password' in resp.text
    for section in POSTS:
        assert install.client.post(f'/admin/settings/{section}', data={'user': 'Administrator'}).status_code == 403
    assert install.saved() == {}


@pytest.mark.parametrize('user', ['Priya', 'Administrator', 'admin', ''])
def test_nobody_else_can_use_the_page(ready, user):
    """Naming the admin is not enough: the browser must have entered the admin password."""
    before = ready.saved()
    other = ready.app.test_client()
    assert other.get(f'/admin/settings?user={user}').location == '/'
    for section in POSTS:
        resp = other.post(f'/admin/settings/{section}', data={
            'user': user, 'instance_name': 'Hacked', 'language': 'en', 'admin_name': 'x', 'member_name': 'Eve', 'action': 'new',
            'site_password': 'hacked', 'site_password_repeat': 'hacked', 'current_password': ADMIN_PASSWORD,
            'admin_password': 'hacked', 'admin_password_repeat': 'hacked'})
        assert resp.location == '/'
    assert ready.saved() == before


def test_another_website_cannot_change_settings(ready):
    client = ready.as_admin()
    for section in POSTS:
        resp = client.post(f'/admin/settings/{section}', data={'user': 'Administrator', 'member_name': 'Eve'},
                           headers={'Sec-Fetch-Site': 'cross-site'})
        assert resp.status_code == 403
    assert ready.config()['family_members'] == ['Priya', 'Dad']


def test_a_setting_from_the_file_is_read_only(install):
    install.write(**FILE)
    install.start()
    page = install.page()
    assert 'config.yml always takes priority' in page and 'Move my settings' in page
    assert re.search(r'name="instance_name"[^>]*value="From the file"[^>]* disabled', page)
    # Sending it anyway changes nothing
    for section, values in {
        'household': {'instance_name': 'Hacked', 'language': 'hi', 'admin_name': 'Me', 'admin_color': 'red'},
        'family': {'member_name': ['Eve']}, 'features': {'feature': ['calendar']}, 'uploads': {'max_upload_mb': '1'},
        'site-password': {'site_password': 'hacked', 'site_password_repeat': 'hacked'},
        'calendar-feed': {'action': 'new'}, 'colours': {'primary_color': 'red'},
    }.items():
        install.save(section, **values)
    saved = install.saved()
    assert not {'instance_name', 'language', 'admin_name', 'family_members', 'max_upload_mb', 'password_hash'} & set(saved)
    assert 'notes' not in saved['feature_toggles'] and saved['feature_toggles']['recipes'] is False
    assert saved.get('theme', {}) == {} and 'token' not in saved.get('calendar_feed', {})
    config = install.config()
    assert config['instance_name'] == 'From the file' and config['feature_toggles']['calendar'] is False
    assert install.client.post('/login', data={'password': 'hacked'}).status_code == 200


def test_secrets_are_not_on_the_page(install):
    install.write(**FILE)
    install.start()
    page = install.page()
    assert FILE['calendar_feed']['token'] not in page and SITE_PASSWORD not in page and 'pbkdf2' not in page
    assert install.config()['password_hash'] not in page
    resp = install.as_admin().get('/admin/settings?user=Administrator')
    assert resp.headers['Cache-Control'] == 'no-store'


def test_every_form_saves(ready):
    client = ready.as_admin()
    save = lambda section, **values: ready.save(section, client, **values)
    assert save('family', member_name=['Priya', 'Zoë', ''], member_color=['teal', '', ''], removed='Dad').location == \
        '/admin/settings?user=Administrator#family'
    save('features', feature=['notes', 'recipes'])
    save('reminders', time_format='24h', calendar_start_day='monday',
         category_key=['', ''], category_label=['Gym class', 'जिम'], category_color=['red', ''])
    save('weather', enabled='1', label='Kolkata', latitude='22,57', longitude='88.36', timezone='Asia/Kolkata',
         units='imperial', view='detailed')
    save('uploads', max_upload_mb='50')
    save('colours', primary_color='teal', sidebar_link_color='rgba(255,255,255,0.9)', text_color='')
    config = ready.config()
    assert config['family_members'] == ['Priya', 'Zoë'] and list(config['member_colors']) == ['Priya']
    assert config['feature_toggles']['recipes'] is True and config['feature_toggles']['calendar'] is False
    assert config['reminders'] == {'time_format': '24h', 'calendar_start_day': 'monday', 'categories': [
        {'key': 'gym-class', 'label': 'Gym class', 'color': 'red'}, {'key': 'category', 'label': 'जिम'}]}
    assert config['weather'] == {'enabled': True, 'label': 'Kolkata', 'latitude': '22.57', 'longitude': '88.36',
                                 'timezone': 'Asia/Kolkata', 'units': 'imperial', 'view': 'detailed'}
    assert config['max_upload_mb'] == 50
    # The primary colour is worked with as a code; an empty colour is the default
    assert config['theme']['primary_color'] == '#008080' and config['theme']['text_color'] == '#0f172a'
    page = ready.page(client)
    assert 'value="Zoë"' in page and 'value="Gym class"' in page and 'value="22.57"' in page
    assert client.get('/').status_code == 200


def test_a_renamed_category_keeps_its_key(ready):
    client = ready.as_admin()
    ready.save('reminders', client, category_key=[''], category_label=['Health'], category_color=[''])
    ready.save('reminders', client, category_key=['health', 'health', 'made-up'], category_label=['Doctor', 'Health', 'Other'],
               category_color=['', '', ''])
    assert [(c['key'], c['label']) for c in ready.config()['reminders']['categories']] == [
        ('health', 'Doctor'), ('health-2', 'Health'), ('other', 'Other')]


@pytest.mark.parametrize('section, values, message', [
    ('household', {'instance_name': '', 'language': 'en'}, 'Give your household a name'),
    ('household', {'instance_name': 'x', 'language': 'xx'}, 'Choose one of the languages'),
    ('household', {'instance_name': 'x', 'language': 'en', 'admin_color': 'red;}'}, 'not a colour'),
    ('family', {'member_name': ['Bob'], 'member_color': ['javascript:1']}, 'not a colour'),
    ('weather', {'latitude': '91', 'longitude': '1'}, 'between -90 and 90'),
    ('weather', {'latitude': 'nan', 'longitude': '1'}, 'between -90 and 90'),
    ('weather', {'latitude': '10'}, 'Fill in both'),
    ('weather', {'timezone': 'Asia/Kolkata&x=1'}, 'not a time zone'),
    ('uploads', {'max_upload_mb': '-1'}, 'number of megabytes'),
    ('uploads', {'max_upload_mb': 'inf'}, 'number of megabytes'),
    ('colours', {'primary_color': 'rgba(1,2,3,1)'}, 'not a colour'),
    ('colours', {'text_color': 'red;} body{display:none'}, 'not a colour'),
    ('colours', {'text_color': '</style><script>'}, 'not a colour'),
    ('site-password', {'site_password': 'abcd', 'site_password_repeat': 'abce'}, 'not the same'),
    ('site-password', {}, 'Type the new site password'),
    ('admin-password', {'current_password': 'wrong', 'admin_password': 'abcd', 'admin_password_repeat': 'abcd'}, 'Incorrect admin password'),
    ('admin-password', {'current_password': ADMIN_PASSWORD}, 'Type the new admin password'),
])
def test_a_value_that_cannot_be_used_is_explained_and_not_saved(ready, section, values, message):
    before = ready.saved()
    resp = ready.save(section, **values)
    assert message in re.search(r'role="alert">(.*?)</p>', resp.text.split('id="page"')[1]).group(1)
    assert ready.saved() == before
    assert resp.headers['HX-Replace-Url'] == '/admin/settings?user=Administrator'


def test_typed_text_cannot_become_html(ready):
    client = ready.as_admin()
    ready.save('household', client, instance_name='"><img src=x onerror=1> & Co', language='en')
    client.post('/admin/settings/rename', data={'user': 'Administrator', 'rename': 'Administrator', 'name': "O'Neil"})
    ready.save('weather', client, enabled='1', label='</script><script>alert(1)</script>')
    ready.save('reminders', client, category_key='', category_label='&lt;img src=x&gt;', category_color='')
    for path in ('/', '/calendar', "/admin/settings?user=O'Neil"):
        page = client.get(path).text
        assert '<img src=x' not in page and '<script>alert(1)' not in page
    assert ready.config()['instance_name'].endswith('& Co') and '&amp;amp;' not in client.get('/').text


def test_removing_someone_says_what_is_unsettled(ready):
    client = ready.as_admin()
    with ready.app.app_context():
        db.session.add(ExpenseEntry(date=date(2026, 1, 2), title='x', amount=100, payer='Priya', split_with='["Priya", "Dad"]'))
        db.session.commit()
    questions = re.findall(r'data-removal="([^"]*)"', ready.page(client))
    assert 'Priya still gets back ₹50' in questions[0] and 'Dad still owes ₹50' in questions[1]
    ready.save('features', client, feature=['notes'])
    assert '₹' not in ''.join(re.findall(r'data-removal="([^"]*)"', ready.page(client)))


def test_nobody_is_removed_without_being_named(ready):
    """A page that was open since before Zoe was added sends a list without them."""
    client = ready.as_admin()
    ready.save('family', client, member_name=['Priya', 'Dad', 'Zoe'])
    page = ready.save('family', client, member_name=['Priya', 'Mom'], member_color=['', ''], removed='Dad').text
    assert 'because Zoe would be removed' in page
    assert re.findall(r'name="member_name" value="(\w+)"', page) == ['Priya', 'Mom', 'Zoe']
    assert '<input type="hidden" name="removed" value="Dad">' in page
    assert ready.config()['family_members'] == ['Priya', 'Dad', 'Zoe']
    ready.save('family', client, member_name=['Priya', 'Mom', 'Zoe'], removed='Dad')
    assert ready.config()['family_members'] == ['Priya', 'Mom', 'Zoe']


def test_what_is_loaded_again_after_saving(ready):
    client = ready.as_admin()
    values = {'instance_name': 'x', 'language': 'en'}
    assert ready.save('household', client, **values).location == '/admin/settings?user=Administrator#household'
    # htmx: the menu and the colours are outside what an update replaces, so the whole page is loaded again
    htmx = {'HX-Request': 'true', 'HX-Request-Type': 'partial'}
    resp = client.post('/admin/settings/household', data={'user': 'Administrator', **values}, headers=htmx)
    assert resp.headers['HX-Refresh'] == 'true'
    resp = client.post('/admin/settings/uploads', data={'user': 'Administrator', 'max_upload_mb': '5'}, headers=htmx)
    assert resp.status_code == 302


def test_the_site_password_on_the_page(ready):
    client = ready.as_admin()
    ready.save('site-password', client, site_password=SITE_PASSWORD, site_password_repeat=SITE_PASSWORD)
    # The admin stays in; a new browser has to log in
    assert client.get('/').status_code == 200
    assert ready.app.test_client().get('/').location == '/login'
    ready.save('site-password', client, remove='1')
    assert 'password_hash' not in ready.saved()
    assert ready.start().client.get('/').status_code == 200


def test_a_site_password_removed_after_the_move_does_not_lock(install):
    install.write(**FILE)
    install.start()
    install.save('move')
    install.path.unlink()
    install.save('site-password', remove='1')
    assert install.start().client.get('/').status_code == 200


def test_the_admin_password_on_the_page(ready):
    client = ready.as_admin()
    other = ready.as_admin()
    ready.save('admin-password', client, current_password=ADMIN_PASSWORD, admin_password='new-one', admin_password_repeat='new-one')
    assert client.get('/admin/settings?user=Administrator').status_code == 200
    # Unlocked with the old password: asked again
    assert other.get('/admin/settings?user=Administrator').location == '/'
    assert other.post('/admin/unlock', json={'password': ADMIN_PASSWORD}).status_code == 403


def test_guessing_the_admin_password_on_the_page_is_limited(ready):
    client = ready.as_admin()
    for _attempt in range(admin.MAX_FAILED_ATTEMPTS):
        ready.save('admin-password', client, current_password='nope', admin_password='abcd', admin_password_repeat='abcd')
    resp = ready.save('admin-password', client, current_password=ADMIN_PASSWORD, admin_password='abcd', admin_password_repeat='abcd')
    assert 'Too many attempts' in resp.text


def test_the_calendar_feed_link_is_shown_once(ready):
    client = ready.as_admin()
    resp = ready.save('calendar-feed', client, action='new')
    link = re.search(r'id="feedLink">(.*?)<', resp.text).group(1)
    assert resp.headers['Cache-Control'] == 'no-store'
    path = link.replace('http://localhost', '')
    assert ready.app.test_client().get(path).text.startswith('BEGIN:VCALENDAR')
    assert path.split('token=')[1] not in ready.page(client) + client.get('/calendar').text + client.get('/').text
    # A new link replaces the old one, and switching the feed off ends it
    second = re.search(r'id="feedLink">http://localhost(.*?)<', ready.save('calendar-feed', client, action='new').text).group(1)
    assert client.get(path).status_code == 404 and client.get(second).status_code == 200
    ready.save('calendar-feed', client)
    assert ready.config()['calendar_feed']['alerts'] is False and client.get(second).status_code == 200
    ready.save('calendar-feed', client, action='off')
    assert client.get(second).status_code == 404


def test_the_api_follows_the_settings_page(ready):
    from app.api import tokens
    with ready.app.app_context():
        settings.refresh()
        _row, secret = tokens.create_token('Hermes', {'notes': 'read'}, False, False)
    call = lambda: ready.client.get('/api/v1/notes', headers={'Authorization': f'Bearer {secret}'}).status_code
    assert call() == 200
    ready.save('features', feature=['calendar'])
    assert call() == 404


# --- Backups ---

def test_an_old_backup_does_not_take_the_settings_away(ready, tmp_path):
    """A backup from before the settings page has none in it; without this, a restore would open HomeHub to everyone."""
    ready.save('site-password', site_password=SITE_PASSWORD, site_password_repeat=SITE_PASSWORD)
    base = tmp_path / 'server'
    (base / 'data').mkdir(parents=True)
    with ready.app.app_context():
        db.session.remove()
        db.engine.dispose()
    source, target = ready.folder / 'app.db', base / 'data' / 'app.db'
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    with sqlite3.connect(target) as conn:
        kept = conn.execute('SELECT value FROM app_setting WHERE key=?', (settings.SAVED_KEY,)).fetchone()[0]
        conn.execute('DROP TABLE app_setting')
    old = backup.create_backup(base_dir=str(base), parts=['database'])
    with sqlite3.connect(source) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    new = backup.create_backup(base_dir=str(base), parts=['database'])
    backup.restore_backup(old, base_dir=str(base))
    read = lambda: sqlite3.connect(target).execute('SELECT value FROM app_setting WHERE key=?', (settings.SAVED_KEY,)).fetchone()[0]
    assert read() == kept and 'password_hash' in kept
    # A backup that has settings brings them back
    with sqlite3.connect(target) as conn:
        conn.execute("UPDATE app_setting SET value='{}' WHERE key=?", (settings.SAVED_KEY,))
    backup.restore_backup(new, base_dir=str(base))
    assert read() == kept


def test_backup_uses_the_same_key():
    assert backup.SAVED_SETTINGS_KEY == settings.SAVED_KEY

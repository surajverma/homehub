"""The household's settings: what config.yml says, then what was saved in the app, then the defaults.

config.yml is optional. A setting that is in it always wins, and the settings page shows it as read-only.
Everything saved in the app is one JSON document in ``app_setting``, shaped like config.yml, except that the
site password is only ever stored as a hash. app/config.py puts the two together.

This module also knows two things: whether an install is brand new, so the setup screen is shown (unless
config.yml already lists the family), and, without a config.yml, whether a config.yml with a site password was there before, so HomeHub stays locked
instead of opening to everyone.
"""
import json
import logging
import secrets
import threading

from flask import current_app, session
from werkzeug.security import check_password_hash, generate_password_hash

from . import admin, config as config_module, db

log = logging.getLogger(__name__)

SAVED_KEY = 'household_settings'
# Kept up to date while there is a config.yml: {"password": true} when it holds a site password
FILE_KEY = 'config_file'
# In the saved settings: what config.yml looked like when it was copied, to tell that it has not changed since
COPIED_KEY = 'copied_from'
# Which browsers are signed in with the site password: {"hash": the password this counts for, "revision": ...}.
# Every change of the password makes a new revision, and a browser stays signed in only as long as its own is the
# current one. Until the first change there is none, and what earlier versions wrote (True) counts.
SITE_LOGIN_KEY = 'site_login'
# Rows of app_setting that a brand-new database can already have: startup writes one, and the other is made with
# "flask set-admin-password", which someone may run before they open HomeHub for the first time
_NOT_DATA = (admin.ADMIN_PASSWORD_KEY, 'added_categories', SITE_LOGIN_KEY)

# One process with threads: a change reads the saved settings, edits them and writes them back
_lock = threading.Lock()


def _read(key: str) -> str:
    admin._ensure_app_setting_table()
    return db.session.execute(db.text('SELECT value FROM app_setting WHERE key=:k'), {'k': key}).scalar() or ''


def _write(key: str, value: dict, commit: bool = True) -> None:
    db.session.execute(
        db.text('INSERT INTO app_setting(key, value) VALUES(:k, :v) ON CONFLICT(key) DO UPDATE SET value=excluded.value'),
        {'k': key, 'v': json.dumps(value, ensure_ascii=False, default=str)})
    if commit:
        db.session.commit()


def saved() -> dict:
    """What was saved in the app, without config.yml and the defaults."""
    return json.loads(_read(SAVED_KEY) or '{}')


def load() -> dict:
    """The settings HomeHub runs on now."""
    return config_module.load_config(_read(SAVED_KEY))


def refresh() -> None:
    """Use the settings as they are now for the rest of this request."""
    current_app.config['HOMEHUB_CONFIG'] = load()


def raw() -> dict:
    """The settings as they were written, for the settings page."""
    return config_module.raw_settings(_read(SAVED_KEY))[0]


def change(edit, together=None) -> None:
    """Change the saved settings: ``edit`` gets them as a dict and changes it.

    ``together`` changes records that belong with it: both are saved, or, when either fails, neither.
    """
    with _lock:
        if together:
            # Nobody else writes from here on, so what ``together`` looks up stays true until it is saved
            db.session.rollback()
            db.session.execute(db.text('BEGIN IMMEDIATE'))
        text = _read(SAVED_KEY)
        values = json.loads(text or '{}')
        if not config_module.has_config_file() and not values.get(config_module.COMPLETE_KEY):
            # An install that never had a config.yml ran on the built-in list so far. From here on its settings
            # are its own, or removing something from that list would bring it back.
            values = {**config_module.raw_settings(text)[0], config_module.COMPLETE_KEY: True}
        try:
            edit(values)
            if together:
                together()
            _write(SAVED_KEY, values)
        except Exception:
            db.session.rollback()
            raise
    refresh()


def not_in_file(values: dict, config: dict) -> dict:
    """The part of ``values`` that config.yml does not decide, so only that is saved."""
    kept = {}
    for name, value in values.items():
        if name in config_module.SECTIONS:
            kept[name] = {line: v for line, v in value.items() if f'{name}.{line}' not in config['from_file']}
        elif name not in config['from_file']:
            kept[name] = value
    return kept


# --- config.yml: what was in it, and moving away from it ---

def _file_note() -> dict:
    return json.loads(_read(FILE_KEY) or '{}')


def remember_file(config: dict) -> None:
    """Note that there is a config.yml, and whether it holds a site password, for the day it is gone."""
    # Before setup there is nothing to protect, and a file that is taken away again must not get in its way
    if not config.get('has_file') or is_new(config):
        return
    note = _about_file(config)
    if _file_note() != note:
        _write(FILE_KEY, note)


def _about_file(config: dict) -> dict:
    return {'password': 'password' in config['from_file'] or 'password_hash' in config['from_file']}


def file_is_gone() -> bool:
    """True when HomeHub used a config.yml that is no longer there and nobody moved its settings into the app."""
    return bool(_read(FILE_KEY)) and not config_module.has_config_file() and not saved().get(config_module.COMPLETE_KEY)


def is_locked(config: dict) -> bool:
    """True when the site password was in a config.yml that is gone. Without this, losing the file would open
    HomeHub to everyone on the network."""
    return not config.get('has_file') and not config.get('password_hash') and bool(_file_note().get('password'))


def set_site_password(password: str | None) -> None:
    """Save the site password as a hash; None removes it, on purpose, so HomeHub does not lock itself either."""
    def edit(values):
        values.pop('password_hash', None)
        if password:
            values['password_hash'] = generate_password_hash(password, method='pbkdf2:sha256')
    change(edit)
    if not password and not config_module.has_config_file() and _file_note():
        _write(FILE_KEY, {'password': False})
    note_site_password(current_app.config['HOMEHUB_CONFIG'])


def copy_from_file() -> bool:
    """"Move my settings": save everything config.yml says, so HomeHub runs the same without it."""
    with _lock:
        stamp = config_module.file_stamp()
        in_file = config_module.read_config_file()
        if stamp is None or in_file is None:
            return False
        password = in_file.pop('password', None)
        values = saved()
        merged = config_module.merge_settings(in_file, values)[0]
        if password:
            # The hash that is known already when it is the same password, so nobody has to log in again
            known = _site_login().get('hash')
            merged['password_hash'] = (known if known and check_password_hash(known, str(password))
                                       else generate_password_hash(str(password), method='pbkdf2:sha256'))
        merged[config_module.COMPLETE_KEY] = True
        merged[COPIED_KEY] = stamp
        _write(SAVED_KEY, merged)
    refresh()
    return True


def is_copied() -> bool:
    """True when config.yml has not changed since its settings were copied, so it can go."""
    stamp = config_module.file_stamp()
    return stamp is not None and saved().get(COPIED_KEY) == stamp


# --- Who is signed in with the site password ---

def _site_login() -> dict:
    return json.loads(_read(SITE_LOGIN_KEY) or '{}')


def _is_same_password(known: str | None, config: dict) -> bool:
    now = config.get('password_hash')
    if known == now or not known or not now:
        return known == now
    # The hash of one in config.yml is made anew each time the file is read
    typed = (config_module.read_config_file() or {}).get('password')
    return bool(typed) and check_password_hash(known, str(typed))


def note_site_password(config: dict) -> None:
    """Sign every browser out when the site password is another one than before, wherever it was changed, or gone."""
    if is_new(config) or is_locked(config):
        return
    state = current_app.extensions.setdefault('homehub_settings', {})
    if state.get('site_login') == (config.get('password_hash'), _read(SITE_LOGIN_KEY)):
        return
    with _lock:
        # Read again: another request may have changed the password since this one began
        config = load()
        if not _read(SITE_LOGIN_KEY):
            _write(SITE_LOGIN_KEY, {'hash': config.get('password_hash')})
        elif not _is_same_password(_site_login().get('hash'), config):
            _write(SITE_LOGIN_KEY, {'hash': config.get('password_hash'), 'revision': secrets.token_hex(8)})
        state['site_login'] = (config.get('password_hash'), _read(SITE_LOGIN_KEY))


def login_mark():
    """What the session of a signed-in browser holds as long as the site password stays the same."""
    return _site_login().get('revision') or True


def sign_in(mark=None) -> None:
    session['authed'] = mark or login_mark()


def is_signed_in() -> bool:
    return bool(session.get('authed')) and session['authed'] == login_mark()


# --- A brand-new install ---

def is_new(config: dict) -> bool:
    """True when there is nothing yet: no saved settings, no data, and no config.yml, now or before. A config.yml
    without family members does not count: setup asks for what is not in it."""
    if 'family_members' in config['from_file']:
        return False
    state = current_app.extensions.setdefault('homehub_settings', {})
    if state.get('in_use'):
        return False
    new = _nothing_saved(config['has_file'])
    if not new:
        # An install never becomes new again, so this is looked up once
        state['in_use'] = True
    return new


def _nothing_saved(has_file: bool) -> bool:
    keys = set(db.session.execute(db.text('SELECT key FROM app_setting')).scalars())
    # The note about a config.yml says something only once that file is gone
    if keys.difference(_NOT_DATA, (FILE_KEY,) if has_file else ()):
        return False
    return not any(db.session.execute(db.select(db.literal(1)).select_from(table).limit(1)).scalar()
                   for table in db.metadata.sorted_tables)


def finish_setup(values: dict, admin_password: str | None, site_password: str | None) -> bool:
    """Save what the setup screen asked for. False when someone else was first: setup works only once."""
    with _lock:
        config = load()
        if 'family_members' in config['from_file'] or not _nothing_saved(config['has_file']):
            return False
        values = {**not_in_file(values, config), config_module.COMPLETE_KEY: True}
        if site_password:
            values['password_hash'] = generate_password_hash(site_password, method='pbkdf2:sha256')
        if admin_password:
            admin.set_admin_password(admin_password)
        if config['has_file']:
            # Together with the rest: the file can be gone before the next request
            _write(FILE_KEY, _about_file(config), commit=False)
        _write(SAVED_KEY, values)
    refresh()
    note_site_password(current_app.config['HOMEHUB_CONFIG'])
    return True

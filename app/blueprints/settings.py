"""The settings page for the admin: everything config.yml can hold, for households that would rather not edit a file.

A setting that is in config.yml is shown and cannot be changed here, because the file always wins (app/settings.py).
Like Backups, the page needs an admin password; the site password is never shown, not even as its hash.
"""
import secrets

from flask import abort, current_app, flash, make_response, redirect, render_template, request, session, url_for
from flask_babel import get_locale, gettext as _

from .. import admin, settings, settings_form as form
from ..blueprints import main_bp
from ..blueprints.calendar_feed import configured_token
from ..blueprints.expenses import open_balances
from ..config import DEFAULT_MAX_UPLOAD_MB, SECTIONS
from ..i18n import available_languages
from ..pages import feature_on, leave_to, redirect_from_htmx, wants_partial
from ..rename import forget_reused, rename_person
from ..security import sanitize_text

GUIDE_URL = 'https://github.com/surajverma/homehub#settings'
MAX_UPLOAD_MB = 1024 * 1024


def _user() -> str:
    return sanitize_text(request.values.get('user', ''))


def _no_store(response):
    response = make_response(response)
    response.headers['Cache-Control'] = 'no-store'
    return response


def _require_admin():
    """None for the unlocked admin, else the response to send instead (same rules as the Backups page)."""
    if not admin.admin_password_enabled():
        return render_template('settings_locked.html', config=current_app.config['HOMEHUB_CONFIG'], guide_url=GUIDE_URL), 403
    if admin.is_admin(_user()):
        return None
    flash(_('Only the admin can change the settings.'), 'error')
    return leave_to('main.index')


# --- What the page shows ---

def _rows(entries, fields) -> list:
    """Family members or categories as rows of a form, whether they are written as a name or with details."""
    rows = []
    for entry in entries if isinstance(entries, list) else []:
        entry = entry if isinstance(entry, dict) else {fields[0]: entry}
        row = {field: '' if entry.get(field) is None else str(entry[field]) for field in fields}
        if row[fields[0]]:
            rows.append(row)
    return rows


def _week_start(value) -> str:
    value = str(value).strip().lower()
    if value in form.WEEKDAYS:
        return value
    return form.WEEKDAYS[int(value)] if value in ('0', '1', '2', '3', '4', '5', '6') else 'sunday'


def _values() -> dict:
    """The settings as the forms show them: as they were written, with the defaults where nothing was."""
    config = current_app.config['HOMEHUB_CONFIG']
    raw = settings.raw()
    reminders = config['reminders']
    feed = config.get('calendar_feed') if isinstance(config.get('calendar_feed'), dict) else {}
    return {
        'instance_name': config['instance_name'],
        'language': str(config['language']).strip().replace('-', '_'),
        'admin_name': config['admin_name'],
        'admin_color': raw.get('admin_color') or '',
        'members': _rows(raw.get('family_members'), ('name', 'color')),
        'features': {name for name, *_rest in form.features() if feature_on(name)},
        'time_format': '24h' if reminders.get('time_format') == '24h' else '12h',
        'calendar_start_day': _week_start(reminders.get('calendar_start_day')),
        'categories': _rows(reminders.get('categories'), ('key', 'label', 'color')),
        'feed_on': configured_token(config) is not None,
        'alerts': feed.get('alerts', True) is not False,
        'weather': config['weather'],
        'max_upload_mb': config.get('max_upload_mb', DEFAULT_MAX_UPLOAD_MB),
        'theme': raw.get('theme') or {},
        'site_password': bool(config.get('password_hash')),
    }


def _typed(section: str) -> dict:
    """What was typed in a form that could not be saved, so nobody has to type it again."""
    typed = request.form
    if section == 'household':
        return {name: typed.get(name, '') for name in ('instance_name', 'language', 'admin_color')}
    if section == 'family':
        rows = [{'name': n, 'color': c} for n, c in zip(typed.getlist('member_name'), typed.getlist('member_color'))]
        return {'members': (rows + [{'name': name, 'color': ''} for name in _unconfirmed_removals()])[:form.MAX_ROWS],
                'removed': typed.getlist('removed')}
    if section == 'reminders':
        return {'time_format': typed.get('time_format', ''), 'calendar_start_day': typed.get('calendar_start_day', ''),
                'categories': [{'key': k, 'label': n, 'color': c} for k, n, c in zip(
                    typed.getlist('category_key'), typed.getlist('category_label'),
                    typed.getlist('category_color'))][:form.MAX_ROWS]}
    if section == 'weather':
        return {'weather': {**typed.to_dict(), 'enabled': bool(typed.get('enabled'))}}
    if section == 'colours':
        return {'theme': typed.to_dict()}
    if section == 'uploads':
        return {'max_upload_mb': typed.get('max_upload_mb', '')}
    return {}


def _removal_questions() -> dict:
    """{family member: what to know before removing them}."""
    balances = open_balances() if feature_on('expense_tracker') else {}
    questions = {}
    for name in current_app.config['HOMEHUB_CONFIG']['family_members']:
        value, amount = balances.get(sanitize_text(name), (0, ''))
        if value > 0:
            questions[name] = _('%(name)s still gets back %(amount)s in Expenses. That stays open, so you may want to settle up first.', name=name, amount=amount)
        elif value < 0:
            questions[name] = _('%(name)s still owes %(amount)s in Expenses. That stays open, so you may want to settle up first.', name=name, amount=amount)
        else:
            questions[name] = _('%(name)s can no longer be chosen. Everything they added stays.', name=name)
    return questions


def _unconfirmed_removals() -> list:
    """Family members who are missing from the list that was sent, though nobody confirmed that they should go: a page
    that was open since before they were added, for example."""
    sent = {*request.form.getlist('member_name'), *request.form.getlist('removed')}
    return [name for name in current_app.config['HOMEHUB_CONFIG']['family_members'] if name not in sent]


def _person_to_rename(typed: str | None = None) -> dict | None:
    """Who the page opens the Rename form for (?rename=Name), and the section it is in."""
    config, name = current_app.config['HOMEHUB_CONFIG'], request.values.get('rename')
    for section, key, names in (('household', 'admin_name', [config['admin_name']]),
                                ('family', 'family_members', config['family_members'])):
        if name in names and not _in_file(key):
            return {'name': name, 'section': section, 'typed': name if typed is None else typed, 'problem': typed is not None,
                    'cancel_url': url_for('main.settings_page', user=_user())}
    return None


def _render(problem: str | None = None, section: str | None = None, feed_link: str | None = None, renaming=None):
    config = current_app.config['HOMEHUB_CONFIG']
    renaming = renaming or _person_to_rename()
    values = _values()
    if problem and not renaming:
        # Fields that config.yml decides are not in what was sent; those keep what the file says
        values.update({key: value for key, value in _typed(section).items() if not _in_file(key)})
    languages = available_languages()
    languages.setdefault(values['language'], values['language'])
    response = _no_store(render_template(
        'settings.html', config=config, user=_user(), values=values, removal_questions=_removal_questions(), in_file=set(config['from_file']),
        problem=problem, problem_section=section, feed_link=feed_link, languages=languages,
        weekdays=list(zip(form.WEEKDAYS, _weekday_names())),
        features=form.features(), theme_colours=form.theme_colours(),
        renaming=renaming,
        copied=settings.is_copied(), file_is_gone=settings.file_is_gone(),
        password_min=admin.ADMIN_PASSWORD_MIN_LENGTH, name_max=form.NAME_MAX_LENGTH, title_max=form.TITLE_MAX_LENGTH,
        max_upload=MAX_UPLOAD_MB, guide_url=GUIDE_URL))
    if request.method == 'POST':
        # The answer to a form is this page too: its address must open the page again on a reload
        response.headers['HX-Replace-Url'] = url_for(
            'main.settings_page', user=_user(), rename=renaming['name'] if renaming else None)
    return response


def _weekday_names() -> list:
    names = get_locale().days['stand-alone']['wide']
    return [names[(i - 1) % 7] for i in range(7)]


@main_bp.route('/admin/settings')
def settings_page():
    denied = _require_admin()
    if denied:
        return denied
    return _render()


# --- Saving ---

def _in_file(name: str) -> bool:
    return name in current_app.config['HOMEHUB_CONFIG']['from_file']


def _household() -> dict:
    config = current_app.config['HOMEHUB_CONFIG']
    values = {}
    if not _in_file('instance_name'):
        values['instance_name'] = form.household_name()
    if not _in_file('language'):
        values['language'] = form.language(str(config['language']))
    if not _in_file('admin_color'):
        values['admin_color'] = form.colour(request.form.get('admin_color'), _('the admin'))
    return values


def _family() -> dict:
    config = current_app.config['HOMEHUB_CONFIG']
    if _in_file('family_members'):
        return {}
    members = form.members(config['admin_name'], config['family_members'])
    missing = _unconfirmed_removals()
    if missing:
        raise form.FormError(_('Nothing was saved, because %(names)s would be removed. To remove someone, use the cross beside their name.', names=', '.join(missing)))
    return {'family_members': members}


def _reminders() -> dict:
    current = current_app.config['HOMEHUB_CONFIG']['reminders'].get('categories')
    values = {'time_format': form.one_of('time_format', ('12h', '24h'), '12h'),
              'calendar_start_day': form.one_of('calendar_start_day', form.WEEKDAYS, 'sunday')}
    if not _in_file('reminders.categories'):
        values['categories'] = form.categories(current if isinstance(current, list) else [])
    return {'reminders': values}


def _uploads() -> dict:
    typed = form.number('max_upload_mb', 0, MAX_UPLOAD_MB, _('The upload limit is a number of megabytes, or 0 for no limit.'))
    return {'max_upload_mb': float(typed) if '.' in typed else int(float(typed or DEFAULT_MAX_UPLOAD_MB))}


# The forms of the page that are saved in the same way: section -> what to save
_SECTIONS = {
    'household': _household,
    'family': _family,
    'features': lambda: {'feature_toggles': form.chosen_features()},
    'reminders': _reminders,
    'weather': lambda: {'weather': form.weather()},
    'uploads': _uploads,
    'colours': lambda: {'theme': form.theme()},
}


def _save(new: dict) -> None:
    """Store the settings in ``new`` that config.yml does not decide; one that is empty goes back to its default."""
    def edit(values):
        for name, value in settings.not_in_file(new, current_app.config['HOMEHUB_CONFIG']).items():
            if name in SECTIONS:
                block = values.get(name) if isinstance(values.get(name), dict) else {}
                value = {line: v for line, v in {**block, **value}.items() if v != ''}
            values[name] = value
        for name in [name for name, value in values.items() if value == '']:
            values.pop(name)
        forget_reused(values)
    settings.change(edit)


def _back(section: str, whole_page: bool = False):
    """Return to the page. ``whole_page`` is for what the menu and the colours are made of, which are not in the
    part of the page that an update replaces."""
    name = current_app.config['HOMEHUB_CONFIG']['admin_name']
    if not whole_page or not wants_partial():
        return redirect(url_for('main.settings_page', user=name, _anchor=None if wants_partial() else section))
    response = make_response('', 200)
    response.headers['HX-Refresh'] = 'true'
    return response


@main_bp.route('/admin/settings/<section>', methods=['POST'])
def save_settings(section):
    denied = _require_admin()
    if denied:
        return denied
    if section not in _SECTIONS:
        abort(404)
    try:
        _save(_SECTIONS[section]())
    except form.FormError as problem:
        return _render(str(problem), section)
    flash(_('Settings saved.'), 'success')
    return _back(section, whole_page=section in ('household', 'family', 'features', 'colours'))


@main_bp.route('/admin/settings/rename', methods=['POST'])
def rename_member():
    denied = _require_admin()
    if denied:
        return denied
    old = request.form.get('rename', '')
    try:
        new = rename_person(old, request.form.get('name', ''))
    except form.FormError as problem:
        renaming = _person_to_rename(typed=request.form.get('name', ''))
        return _render(str(problem), renaming['section'] if renaming else 'family', renaming=renaming)
    flash(_('%(old)s is called %(new)s now, also on everything that was saved before.', old=old, new=new), 'success')
    admin_name = current_app.config['HOMEHUB_CONFIG']['admin_name']
    # The whole page is loaded again, because the name is in the menu too
    if new == admin_name:
        # Under another address: the one that is open names the admin as they were called before
        return leave_to('main.settings_page', user=admin_name, _anchor='household')
    return _back('family', whole_page=True)


@main_bp.route('/admin/settings/move', methods=['POST'])
def move_settings():
    denied = _require_admin()
    if denied:
        return denied
    if settings.copy_from_file():
        flash(_('Your settings are saved in HomeHub. The steps to switch over are at the top of the page.'), 'success')
    else:
        flash(_('There is no config.yml to move settings from.'), 'info')
    return _back('file')


@main_bp.route('/admin/settings/site-password', methods=['POST'])
def save_site_password():
    denied = _require_admin()
    if denied:
        return denied
    if _in_file('password'):
        flash(_('The site password is set in config.yml. Change it there.'), 'error')
        return _back('passwords')
    if request.form.get('remove'):
        settings.set_site_password(None)
        flash(_('The site password is removed. Everyone on your network can open HomeHub.'), 'success')
        return _back('passwords')
    try:
        password = form.new_password('site_password', form.SITE_PASSWORD_MIN_LENGTH)
        if not password:
            raise form.FormError(_('Type the new site password.'))
    except form.FormError as problem:
        return _render(str(problem), 'site-password')
    settings.set_site_password(password)
    # Whoever chose it has not to log in with it
    session['authed'] = True
    flash(_('Site password saved.'), 'success')
    return _back('passwords')


@main_bp.route('/admin/settings/admin-password', methods=['POST'])
def save_admin_password():
    denied = _require_admin()
    if denied:
        return denied
    try:
        # Asked for again: a browser that was left unlocked must not be enough to lock the admin out
        form.known_admin_password('current_password')
        password = form.new_password('admin_password', admin.ADMIN_PASSWORD_MIN_LENGTH)
        if not password:
            raise form.FormError(_('Type the new admin password.'))
    except form.FormError as problem:
        return _render(str(problem), 'admin-password')
    admin.set_admin_password(password)
    admin.unlock_session()
    flash(_('Admin password saved. Other browsers ask for it again.'), 'success')
    return _back('passwords')


@main_bp.route('/admin/settings/calendar-feed', methods=['POST'])
def new_feed_link():
    """Make a new address for the calendar feed, or switch the feed off. The address opens the reminders without a
    login, so like an API token it is shown once, in the answer to the request that makes it."""
    denied = _require_admin()
    if denied:
        return denied
    action = request.form.get('action')
    if action in ('new', 'off') and _in_file('calendar_feed.token'):
        flash(_('The calendar feed is set in config.yml. Change it there.'), 'error')
        return _back('feed')
    if action == 'new':
        token = secrets.token_urlsafe(32)
        _save({'calendar_feed': {'token': token}})
        return _render(feed_link=url_for('main.calendar_feed', token=token, _external=True))
    if action == 'off':
        _save({'calendar_feed': {'token': ''}})
        flash(_('The calendar feed is off. Links made before no longer work.'), 'success')
    else:
        _save({'calendar_feed': {'alerts': bool(request.form.get('alerts'))}})
        flash(_('Settings saved.'), 'success')
    return _back('feed')

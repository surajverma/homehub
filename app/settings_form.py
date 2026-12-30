"""Reads and checks what someone fills in on the setup screen and the settings page (app/settings.py saves it).

Each function returns values shaped like config.yml. A value that cannot be used raises FormError, whose message
is shown above the form; what was typed stays in it.
"""
import re

from flask import request
from flask_babel import gettext as _, ngettext, pgettext

from . import admin
from .config import _parse_colour
from .i18n import available_languages
from .pages import plain
from .security import sanitize_text

NAME_MAX_LENGTH = 40
TITLE_MAX_LENGTH = 60
MAX_ROWS = 50
SITE_PASSWORD_MIN_LENGTH = admin.ADMIN_PASSWORD_MIN_LENGTH
WEEKDAYS = ('sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday')
# Everyone may act as the admin under these names, besides the admin's own (admin.admin_aliases)
RESERVED_NAMES = ('admin', 'administrator')
# Shades a colour picker cannot make but a theme may use, such as rgba(255,255,255,0.95)
_CSS_COLOUR_RE = re.compile(r'^(?:rgb|hsl)a?\([0-9.,%/ ]{1,60}\)$|^transparent$', re.IGNORECASE)
_TIMEZONE_RE = re.compile(r'^[A-Za-z0-9_+\-/]{1,64}$')


class FormError(ValueError):
    """Something in the form cannot be used; the text is for the person who filled it in."""


def features() -> list:
    """(line in feature_toggles, icon, name, what it is) of every feature, in the order of the menu."""
    return [
        ('calendar', 'fa-calendar-days', _('Calendar'), _('Reminders and events')),
        ('notes', 'fa-note-sticky', _('Notes'), _('Shared and personal notes')),
        ('shared_cloud', 'fa-cloud', _('Shared Cloud'), _('Files for everyone')),
        ('shopping_list', 'fa-cart-shopping', _('Shopping'), _('One list for the household')),
        ('chores', 'fa-list-check', _('Chores'), _('To-dos, also repeating ones')),
        ('recipes', 'fa-utensils', _('Recipes'), _('Recipes with their ingredients')),
        ('expiry_tracker', 'fa-hourglass-half', _('Expiry'), _('What to use before it expires')),
        ('expense_tracker', 'fa-wallet', _('Expenses'), _('Spending, splits and budgets')),
        ('who_is_home', 'fa-house-user', _('Who is home'), _('On the Home page')),
        ('personal_status', 'fa-comment', _('Status'), _('A short message per person on the Home page')),
        ('url_shortener', 'fa-link', _('Short links'), _('Extra tool')),
        ('media_downloader', 'fa-download', _('Media'), _('Extra tool: download videos and audio')),
        ('pdf_compressor', 'fa-file-pdf', _('PDF'), _('Extra tool: make PDF files smaller')),
        ('qr_generator', 'fa-qrcode', _('QR codes'), _('Extra tool')),
    ]


# On in a new install; the extra tools are off unless someone wants them
NEW_INSTALL_FEATURES = ('calendar', 'notes', 'shared_cloud', 'shopping_list', 'chores', 'recipes', 'expiry_tracker',
                        'expense_tracker', 'who_is_home', 'personal_status')


def text(value, limit: int) -> str:
    """One line of typed text. Settings are kept as they were typed, like the ones in config.yml, not with & and <
    written as entities: every page escapes them."""
    return plain(sanitize_text(' '.join(str(value or '').split())))[:limit].strip()


def household_name() -> str:
    name = text(request.form.get('instance_name'), TITLE_MAX_LENGTH)
    if not name:
        raise FormError(_('Give your household a name.'))
    return name


def language(current: str = '') -> str:
    code = request.form.get('language') or ''
    if code != current and code not in available_languages():
        raise FormError(_('Choose one of the languages in the list.'))
    return code


def person_name(value) -> str:
    name = ' '.join(str(value or '').split())
    if len(name) > NAME_MAX_LENGTH:
        raise FormError(_('"%(name)s" is too long. A name can have %(num)s characters.', name=name[:NAME_MAX_LENGTH], num=NAME_MAX_LENGTH))
    # A name is also what a record is saved under, and there < > and & would be written differently
    if re.search(r'[<>&]', name) or name != sanitize_text(name):
        raise FormError(_('A name cannot contain <, > or &.'))
    return name


def new_admin_name(typed, family) -> str:
    name = person_name(typed)
    if not name:
        raise FormError(_('Give the admin a name.'))
    if name.casefold() in {m.casefold() for m in family}:
        raise FormError(_('%(name)s is already a family member. The admin is a separate user and needs a name of its own.', name=name))
    return name


def member_name(typed, admin_name: str) -> str:
    name = person_name(typed)
    if not name:
        raise FormError(_('Type the new name.'))
    if name.casefold() in (*RESERVED_NAMES, admin_name.casefold()):
        raise FormError(_('"%(name)s" is the name of the admin, so a family member cannot have it.', name=name))
    return name


def members(admin_name: str, current=()) -> list:
    """family_members as config.yml has them: a name, or a name with a colour. Empty rows are left out.
    ``current`` are the names in the list now."""
    names = request.form.getlist('member_name')[:MAX_ROWS]
    colours = request.form.getlist('member_color')
    found, seen = [], set()
    for i, typed in enumerate(names):
        if not str(typed).strip():
            continue
        # Who is in the list already stays, also under a name that would not be accepted today
        name = typed if typed in current else member_name(typed, admin_name)
        key = name.casefold()
        if key in seen:
            raise FormError(_('"%(name)s" is in the list twice. Every family member needs a name of their own.', name=name))
        seen.add(key)
        picked = colour(colours[i] if i < len(colours) else '', name)
        found.append({'name': name, 'color': picked} if picked else name)
    if not found:
        raise FormError(_('Add at least one family member.'))
    return found


def colour(value, what: str, any_css: bool = False) -> str:
    """A colour name or hex colour, as typed; empty for the default."""
    typed = str(value or '').strip()
    if not typed or _parse_colour(typed) or (any_css and _CSS_COLOUR_RE.match(typed)):
        return typed
    raise FormError(_('"%(colour)s" for %(what)s is not a colour HomeHub knows. Use a name such as teal or a code such as #2563eb.',
                      colour=typed[:40], what=what))


def chosen_features() -> dict:
    chosen = set(request.form.getlist('feature'))
    return {name: name in chosen for name, *_rest in features()}


def new_password(field: str, minimum: int) -> str:
    """A new password typed twice, or '' when both fields are empty."""
    password, repeated = request.form.get(field, ''), request.form.get(field + '_repeat', '')
    if not password and not repeated:
        return ''
    if password != repeated:
        raise FormError(_('The two passwords are not the same.'))
    if len(password) < minimum:
        raise FormError(_('A password needs at least %(num)s characters.', num=minimum))
    return password


def known_admin_password(field: str) -> None:
    """Check the admin password once more, with the same limit on wrong attempts as the unlock box."""
    client = request.remote_addr or 'unknown'
    wait = admin.unlock_wait_seconds(client)
    if wait:
        raise FormError(ngettext('Too many attempts. Try again in %(num)s second.',
                                 'Too many attempts. Try again in %(num)s seconds.', wait))
    if not admin.try_unlock(request.form.get(field, ''), client):
        raise FormError(_('Incorrect admin password'))


def categories(current: list) -> list:
    """Reminder categories. A reminder keeps the key of its category, so an existing one keeps its key when it is renamed."""
    keys, labels = request.form.getlist('category_key'), request.form.getlist('category_label')
    colours = request.form.getlist('category_color')
    known = {str(c.get('key')) for c in current if isinstance(c, dict) and c.get('key')}
    rows = [(keys[i] if i < len(keys) and keys[i] in known else '', text(label, NAME_MAX_LENGTH),
             colours[i] if i < len(colours) else '') for i, label in enumerate(labels[:MAX_ROWS])]
    rows = [row for row in rows if row[1]]
    taken = {key for key, _label, _colour in rows if key} | known
    found, seen = [], set()
    for key, label, typed in rows:
        if key in seen:
            key = ''
        if not key:
            stem = re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-') or 'category'
            key, n = stem, 2
            while key in taken:
                key, n = f'{stem}-{n}', n + 1
            taken.add(key)
        seen.add(key)
        category = {'key': key, 'label': label}
        picked = colour(typed, label)
        found.append({**category, 'color': picked} if picked else category)
    return found


def one_of(field: str, options, fallback: str) -> str:
    value = request.form.get(field, '')
    return value if value in options else fallback


def number(field: str, low: float, high: float, message: str) -> str:
    """A number within its limits, as typed; empty when nothing was."""
    typed = (request.form.get(field) or '').strip().replace(',', '.')
    if not typed:
        return ''
    try:
        value = float(typed)
    except ValueError:
        raise FormError(message) from None
    if not low <= value <= high:
        raise FormError(message)
    return typed


def weather() -> dict:
    latitude = number('latitude', -90, 90, _('The latitude is a number between -90 and 90.'))
    longitude = number('longitude', -180, 180, _('The longitude is a number between -180 and 180.'))
    if bool(latitude) != bool(longitude):
        raise FormError(_('Fill in both the latitude and the longitude, or leave both empty.'))
    zone = (request.form.get('timezone') or '').strip()
    if zone and not _TIMEZONE_RE.match(zone):
        raise FormError(_('That is not a time zone. Write it like Asia/Kolkata, or leave it empty.'))
    return {
        'enabled': bool(request.form.get('enabled')),
        'label': text(request.form.get('label'), TITLE_MAX_LENGTH),
        'latitude': latitude, 'longitude': longitude, 'timezone': zone,
        'units': one_of('units', ('metric', 'imperial'), 'metric'),
        'view': one_of('view', ('compact', 'detailed'), 'compact'),
    }


def theme_colours() -> list:
    """(line in theme, name) of every colour of the app, the most used first."""
    return [
        ('primary_color', _('Main colour')),
        ('background_color', _('Background')),
        ('card_background_color', _('Cards')),
        ('text_color', pgettext('colour', 'Text')),
        ('secondary_color', _('Second colour')),
        ('sidebar_background_color', _('Menu')),
        ('sidebar_text_color', _('Menu headings')),
        ('sidebar_link_color', _('Menu links')),
        ('sidebar_link_border_color', _('Menu link borders')),
        ('sidebar_active_color', _('Current page in the menu')),
        ('sidebar_active_text_color', _('Text of the current page')),
    ]


def theme() -> dict:
    values = {}
    for line, label in theme_colours():
        # The pages work out other shades from these two, so they have to be plain colours
        plain_only = line in ('primary_color', 'card_background_color')
        typed = colour(request.form.get(line), label, any_css=not plain_only)
        values[line] = _parse_colour(typed) if typed and plain_only else typed
    return values

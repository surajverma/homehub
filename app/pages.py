"""Shared pieces of the web pages: htmx updates, addresses that keep their view, tags and people.

A page is one template for both ways of asking for it. ``{% extends layout %}`` renders the whole page
(base.html) for a normal visit, and only its content (partial.html) when htmx asks for an update. Routes
do not need to know which: they answer a form with the usual redirect, and the browser follows it to the
updated page. docs/design-rules.md explains how to build a page this way.
"""
import calendar
import html
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit

from babel.dates import format_date, format_skeleton, get_day_names
from flask import abort, current_app, flash, jsonify, make_response, redirect, render_template, request, url_for
from flask_babel import gettext as _, ngettext, pgettext

from .i18n import active_language
from .recurrence import rule_interval_unit
from .security import sanitize_tags

# Rows of finished items (bought, done) shown at first; "Show more" adds as many again
DONE_PAGE_SIZE = 20


def wants_partial() -> bool:
    """True when htmx asks for an update of the page that is open, rather than a whole page."""
    headers = request.headers
    return (headers.get('HX-Request') == 'true'
            and headers.get('HX-Request-Type') == 'partial'
            and headers.get('HX-History-Restore-Request') != 'true')


def redirect_from_htmx(target: str):
    """Send the whole browser window to ``target``, for an answer that must not land inside the page."""
    response = make_response('', 200)
    response.headers['HX-Redirect'] = target
    return response


def leave_to(endpoint: str, **values):
    """Redirect to another page. A redirect alone would put that page inside the one that is open when htmx asked."""
    target = url_for(endpoint, **values)
    return redirect_from_htmx(target) if wants_partial() else redirect(target)


def _source():
    """The address of the page that sent this request, split into its parts."""
    try:
        return urlsplit(request.headers.get('HX-Current-URL') or request.referrer or '')
    except ValueError:
        return urlsplit('')


def came_from(endpoint: str) -> bool:
    """True when the request was sent from that page, for an action that two pages share."""
    return _source().path == url_for(endpoint)


def back_to(endpoint: str, *keep: str, **values):
    """Redirect to a page after a change, in the view it was changed from.

    ``keep`` names the query parameters that make up the view, such as a tag filter. They are read from
    the address of the page that sent the form, and only when that is this same page. Nothing else is
    taken from that address, so it cannot send anyone anywhere else.
    """
    target = url_for(endpoint, **values)
    source = _source()
    if source.path == urlsplit(target).path:
        view = {}
        for name, value in parse_qsl(source.query):
            if name in keep and name not in values:
                view.setdefault(name, []).append(value)
        target = url_for(endpoint, **values, **view)
    return redirect(target)


def date_arg(name: str) -> date | None:
    """A date (2026-12-31) from the address, or None."""
    return parse_date(request.args.get(name))


def parse_date(value) -> date | None:
    """A typed date (2026-12-31), or None. The first and last years Python knows are no real dates either:
    counting a week on from them fails."""
    try:
        day = datetime.strptime((value or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None
    return day if 1900 <= day.year <= 2200 else None


def number_arg(name: str, default: int | None = None) -> int | None:
    """A whole number of 1 or more from the address, or ``default``."""
    value = request.args.get(name, type=int)
    return value if value and 0 < value < 2 ** 31 else default


# Tags

def stored_tags(raw) -> list:
    """The tags in a record's JSON column, as a list of text."""
    try:
        tags = json.loads(raw or '[]')
    except (TypeError, ValueError):
        return []
    return [t for t in tags if isinstance(t, str) and t.strip()] if isinstance(tags, list) else []


def form_tags(name: str = 'tags') -> list:
    """Tags from a form, sanitised: a JSON list from the tag field, or words with commas between them."""
    raw = (request.form.get(name) or '').strip()
    if not raw:
        return []
    try:
        tags = json.loads(raw)
    except ValueError:
        tags = raw.split(',')
    if not isinstance(tags, list):
        tags = []
    return list(dict.fromkeys(sanitize_tags(t.strip() for t in tags if isinstance(t, str))))


def selected_tags() -> list:
    """The tags a list is filtered by: ``?tag=Milk&tag=Eggs``, or the older ``?tags=["Milk", "Eggs"]``."""
    tags = [t.strip() for t in request.args.getlist('tag') if t.strip()] or stored_tags(request.args.get('tags'))
    return list(dict.fromkeys(tags))


def with_any_tag(rows, tags: list) -> list:
    """The rows that carry at least one of ``tags``; all of them when none is chosen."""
    if not tags:
        return list(rows)
    wanted = set(tags)
    return [row for row in rows if wanted.intersection(stored_tags(row.tags))]


def tag_summary(rows) -> list:
    """Every tag used by ``rows`` with how many rows carry it, in alphabetical order."""
    counts = {}
    for row in rows:
        for tag in set(stored_tags(row.tags)):
            counts[tag] = counts.get(tag, 0) + 1
    return sorted(counts.items(), key=lambda pair: pair[0].casefold())


def tag_hue(tag) -> int:
    """The colour (0-359) of a tag, always the same for the same text. tag-input.js does the same sum."""
    total = 0
    encoded = plain(tag).encode('utf-16-le', 'surrogatepass')
    for i in range(0, len(encoded), 2):
        total = (total * 31 + int.from_bytes(encoded[i:i + 2], 'little')) & 0xFFFFFFFF
    if total >= 0x80000000:
        total -= 0x100000000
    return abs(total) % 360


def plain(value) -> str:
    """Stored text as it was typed. It is stored with & and < written as entities, and the templates
    escape it again, so without this "Fish & chips" would show as "Fish &amp; chips"."""
    return html.unescape(str(value or ''))


# Dates and people

def plain_number(value) -> str:
    """A number for a field or a sentence: 2 rather than 2.0, and 0.0000001 rather than 1e-07.
    Empty for None; text that was typed stays as it is."""
    if value is None or isinstance(value, str):
        return value or ''
    text = format(Decimal(repr(float(value))), 'f')
    return text.rstrip('0').rstrip('.') if '.' in text else text


def _config() -> dict:
    return current_app.config.get('HOMEHUB_CONFIG') or {}


def day_name(value, today: date | None = None) -> str:
    """A date as people say it: Today, Tomorrow, Yesterday, or "Tue, Dec 29" (with the year when it is not this one)."""
    if isinstance(value, datetime):
        value = value.date()
    if not isinstance(value, date):
        return ''
    today = today or date.today()
    named = {0: _('Today'), 1: _('Tomorrow'), -1: _('Yesterday')}.get((value - today).days)
    if named:
        return named
    return format_skeleton('MMMEd' if value.year == today.year else 'yMMMd', value, locale=active_language())


def short_date(value) -> str:
    """A date in as little room as possible: "Dec 29"."""
    return format_skeleton('MMMd', value, locale=active_language())


def month_name(value) -> str:
    """The month and year above a calendar: "December 2026"."""
    return format_skeleton('yMMMM', value, locale=active_language())


def long_date(value) -> str:
    """The date under the greeting on the Home page: "Saturday, December 26, 2026"."""
    return format_date(value, 'full', locale=active_language())


def full_date(value) -> str:
    """A date with its year, for things that can be far away: "Dec 29, 2026"."""
    return format_skeleton('yMMMd', value, locale=active_language()) if value else ''


def clock_time(value) -> str:
    """The time of day in the household's format (reminders > time_format)."""
    if (_config().get('reminders') or {}).get('time_format') == '24h':
        return value.strftime('%H:%M')
    return value.strftime('%I:%M %p').lstrip('0').lower()


def time_of_day(value) -> str:
    """A stored "17:30" in the household's format; nothing for an empty or broken one."""
    try:
        return clock_time(datetime.strptime(value or '', '%H:%M'))
    except ValueError:
        return ''


def short_time(value) -> str:
    """When something was added (stored in UTC), kept short: the time for today, otherwise the day."""
    if not isinstance(value, datetime):
        return ''
    local = (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone()
    today = datetime.now().date()
    if local.date() == today:
        return clock_time(local)
    if local.date() == today - timedelta(days=1):
        return _('Yesterday')
    return format_skeleton('MMMd' if local.year == today.year else 'yMMMd', local, locale=active_language())


def repeats(rule) -> str:
    """How often a recurring rule comes round, in words: "Every day", "Every 2 weeks"."""
    interval, unit = rule_interval_unit(rule)
    return {
        'day': lambda: ngettext('Every day', 'Every %(num)s days', interval),
        'week': lambda: ngettext('Every week', 'Every %(num)s weeks', interval),
        'month': lambda: ngettext('Every month', 'Every %(num)s months', interval),
        'year': lambda: ngettext('Every year', 'Every %(num)s years', interval),
    }.get(unit, lambda: '')()


def person_colour(name) -> str:
    """The CSS colour of a person: the one picked in the settings, else the palette by their place in family_members."""
    config = _config()
    picked = (config.get('member_colors') or {}).get(name)
    if picked:
        return f"var({picked['var']})"
    people = list(config.get('family_members') or []) + [config.get('admin_name')]
    if name in people:
        return f'var(--chart-{people.index(name) % 8 + 1})'
    return 'var(--chart-other)'


# A month as a grid

def first_weekday() -> int:
    """The day a week starts on (0 is Monday), from reminders > calendar_start_day."""
    names = ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday']
    settings = (current_app.config.get('HOMEHUB_CONFIG') or {}).get('reminders') or {}
    wanted = str(settings.get('calendar_start_day', 'sunday')).strip().lower()
    if wanted in names:
        index = names.index(wanted)
    else:
        index = int(wanted) if wanted in ('0', '1', '2', '3', '4', '5', '6') else 0
    return (index - 1) % 7


def month_weeks(month: date) -> list:
    """The month as weeks of seven dates, with the days of its neighbours that complete them."""
    return calendar.Calendar(first_weekday()).monthdatescalendar(month.year, month.month)


def weekday_names(width: str = 'abbreviated') -> list:
    names = get_day_names(width, context='stand-alone', locale=active_language())
    return [names[(first_weekday() + i) % 7] for i in range(7)]


def month_of(day: date, step: int = 0) -> date:
    """The first of the month ``day`` is in, or of one ``step`` months away. Kept within the years a
    calendar has a use for, so an odd address cannot ask for a month that does not exist."""
    index = min(max(day.year * 12 + day.month - 1 + step, 1900 * 12), 2200 * 12)
    return date(index // 12, index % 12 + 1, 1)


# Sidebar

def feature_on(name: str) -> bool:
    toggles = _config().get('feature_toggles') or {}
    return bool(toggles.get(name, name in ('calendar', 'expense_tracker')))


# The addresses of every feature. Some answers live outside its own page: a short link that was shared
# (/s/...) keeps working, and the Trash, Undo and /api/v1 (app/api/tokens.py) have their own rules.
FEATURE_PATHS = {
    'calendar': ('/calendar', '/calendar.ics', '/api/reminders', '/api/recurring_rules'),
    'notes': ('/notes',),
    'shared_cloud': ('/upload', '/uploads'),
    'shopping_list': ('/shopping', '/api/shopping'),
    'chores': ('/chores', '/api/chores'),
    'recipes': ('/recipes', '/api/recipes'),
    'expiry_tracker': ('/expiry',),
    'expense_tracker': ('/expenses', '/api/expenses'),
    'url_shortener': ('/shorten',),
    'media_downloader': ('/media',),
    'pdf_compressor': ('/pdfs',),
    'qr_generator': ('/qr',),
    'who_is_home': ('/whoishome',),
    'personal_status': ('/status',),
}


def feature_of(rule: str) -> str | None:
    """The feature a route belongs to, from its URL rule ("/chores/toggle/<int:chore_id>"); None for a shared page."""
    for feature, paths in FEATURE_PATHS.items():
        if any(rule == path or rule.startswith(path + '/') for path in paths):
            return feature
    return None


def switched_off_response():
    """The "not found" answer for a page or action of a feature that is switched off; None for anything else."""
    feature = feature_of(request.url_rule.rule) if request.url_rule else None
    if feature is None or feature_on(feature):
        return None
    if request.endpoint == 'main.calendar_feed':
        # Answers without the site password, so it says nothing about HomeHub
        abort(404)
    if wants_partial():
        # It was switched off while the page was open
        flash(_('This feature is switched off.'), 'error')
        return redirect_from_htmx(url_for('main.index'))
    if request.path.startswith('/api/'):
        return jsonify({'ok': False, 'error': _('This feature is switched off.')}), 404
    in_file = f'feature_toggles.{feature}' in _config().get('from_file', ())
    return render_template('switched_off.html', config=_config(), in_file=in_file), 404


def trash_count() -> int:
    """How many things are in the trash, for the number beside its sidebar link."""
    from .trash import count_entries
    return count_entries()


def nav_groups() -> list:
    """The sidebar: (group, [(address, icon, label)]). A feature that is switched off is left out."""
    groups = [
        (_('Family'), [
            (None, '/', 'fa-house', pgettext('page', 'Home')),
            ('calendar', '/calendar', 'fa-calendar-days', _('Calendar')),
            ('notes', '/notes', 'fa-note-sticky', _('Notes')),
            ('shared_cloud', '/upload', 'fa-cloud', _('Shared Cloud')),
        ]),
        (_('Lists'), [
            ('shopping_list', '/shopping', 'fa-cart-shopping', _('Shopping')),
            ('chores', '/chores', 'fa-list-check', _('Chores')),
            ('recipes', '/recipes', 'fa-utensils', _('Recipes')),
            ('expiry_tracker', '/expiry', 'fa-hourglass-half', _('Expiry')),
        ]),
        (_('Money'), [
            ('expense_tracker', '/expenses', 'fa-wallet', _('Expenses')),
        ]),
        (_('Tools'), [
            ('url_shortener', '/shorten', 'fa-link', _('Short links')),
            ('media_downloader', '/media', 'fa-download', _('Media')),
            ('pdf_compressor', '/pdfs', 'fa-file-pdf', _('PDF')),
            ('qr_generator', '/qr', 'fa-qrcode', _('QR codes')),
        ]),
    ]
    shown = [(name, [link[1:] for link in links if link[0] is None or feature_on(link[0])]) for name, links in groups]
    return [(name, links) for name, links in shown if links]


def init_app(app):
    app.add_template_filter(tag_hue)
    app.add_template_filter(stored_tags)
    app.add_template_filter(plain)
    app.add_template_filter(plain_number)
    app.add_template_filter(day_name)
    app.add_template_filter(full_date)
    app.add_template_filter(repeats)
    app.add_template_filter(short_time)
    app.add_template_filter(clock_time)
    app.add_template_filter(time_of_day)
    app.add_template_filter(month_name)
    app.add_template_filter(short_date)
    app.add_template_filter(long_date)

    @app.context_processor
    def inject_layout():
        return {
            'layout': 'partial.html' if wants_partial() else 'base.html',
            'feature_on': feature_on,
            'person_colour': person_colour,
            'trash_count': trash_count,
            'nav_groups': nav_groups,
        }

    @app.after_request
    def mark_partial(response):
        # The same address answers with a page or with a piece of it, so caches must keep them apart
        if response.mimetype == 'text/html':
            response.vary.add('HX-Request')
        if request.headers.get('HX-Request') == 'true' and request.endpoint != 'static':
            response.headers['Cache-Control'] = 'no-store'
        return response

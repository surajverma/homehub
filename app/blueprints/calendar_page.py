"""The Calendar page: the month, and the reminders of a day, a week or the month beside it."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from flask import abort, current_app, flash, render_template, request, session, url_for
from flask_babel import gettext as _
from flask_babel import ngettext

from ..admin import can_modify
from ..agenda import (by_day, chores_between, reminder_event, reminders_between, repeating_reminders_between,
                      rule_event)
from ..blueprints import main_bp
from ..clock import utcnow
from ..models import RecurringReminder, Reminder, db
from ..pages import (back_to, came_from, date_arg, month_of, month_weeks, number_arg, parse_date, plain,
                     weekday_names)
from ..recurrence import UNITS, first_on_or_after, rule_interval_unit
from ..security import sanitize_html, sanitize_text
from ..undo import flash_undo, offer_batch_undo, offer_undo, restorer, stamp, valid_ids
from .dashboard import (_clean_category, _parse_time_param, _validate_range, change_reminder_rule, delete_reminder_rule,
                        live_reminder_or_404, live_reminders, rule_has_past, save_one_off_reminder, trash_reminder,
                        trash_reminder_rule, week_bounds)
from .home import HOME_VIEW

VIEWS = ('day', 'week', 'month')
# What the address keeps after a change
_VIEW = ('date', 'month', 'view', 'cat', 'q', 'select')
SEARCH_LIMIT = 100
COMING_UP_DAYS, COMING_UP_ROWS = 14, 5


@main_bp.route('/calendar', methods=['GET', 'POST'])
def calendar_page():
    if request.method == 'POST':
        return _save()
    return _render()


def reminder_categories() -> dict:
    """{key: (label, colour or None)} from reminders > categories in config.yml."""
    entries = ((current_app.config['HOMEHUB_CONFIG'].get('reminders') or {}).get('categories')) or []
    if not isinstance(entries, list):
        return {}
    return {str(e['key']): (e.get('label') or e['key'], e.get('color') or None)
            for e in entries if isinstance(e, dict) and e.get('key')}


def _view() -> str:
    """Day, week or month: from the address, else the one this browser used last."""
    view = request.args.get('view')
    if view in VIEWS:
        if session.get('calendar_view') != view:
            session['calendar_view'] = view
        return view
    return session.get('calendar_view') if session.get('calendar_view') in VIEWS else 'day'


def _render(form: SimpleNamespace | None = None):
    """The page. ``form``: what was typed in a form that had a problem, shown again."""
    today = date.today()
    asked_month = date_arg('month')
    day = date_arg('date')
    if form is not None:
        day = form.date
    if day is None:
        # Another month was opened: its first day, or today when that is in it
        day = asked_month if asked_month and month_of(asked_month) != month_of(today) else today
    month = month_of(asked_month or day)
    weeks = month_weeks(month)
    view = _view()
    category = _clean_category(request.args.get('cat'))
    query = sanitize_text(request.args.get('q'))

    window = weeks[0][0], weeks[-1][-1]
    in_grid = _wanted(reminders_between(*window) + repeating_reminders_between(*window) + chores_between(*window), category)

    start, end = {'day': (day, day), 'week': week_bounds(day), 'month': (month, month_of(month, 1) - timedelta(days=1))}[view]
    in_view = reminders_between(start, end) + repeating_reminders_between(start, end) + chores_between(start, end)
    done = _wanted(reminders_between(start, end, done=True), category)
    if query:
        groups, done = _search(query, category, today), []
    else:
        groups = _groups(_wanted(in_view, category), view, start, end)
        if view == 'day' and not category:
            coming = _coming_up(day)
            if coming:
                groups.append(('coming', None, coming))

    categories = reminder_categories()
    counts = {key: sum(1 for e in in_view if e.category == key) for key in categories}
    return render_template(
        'calendar.html',
        config=current_app.config['HOMEHUB_CONFIG'],
        today=today, day=day, month=month, previous_month=month_of(month, -1), next_month=month_of(month, 1),
        weeks=weeks, weekdays=weekday_names(), events_on=by_day(in_grid, *window),
        view=view, view_start=start, view_end=end,
        groups=groups, done=done,
        categories=categories, category=category, counts=counts,
        query=query, selecting='select' in request.args,
        form=form or _open_form(day),
        address=_address(day, asked_month, view, category, query),
    )


def _address(day, month, view, category, query):
    """The address of this view with some of it changed: address(view='week'); None leaves a part out."""
    now = {'date': day, 'month': month if month and month_of(month) != month_of(day) else None, 'view': view,
           'cat': category, 'q': query or None}

    def address(**changes):
        return url_for('main.calendar_page', **{k: v for k, v in {**now, **changes}.items() if v is not None})
    return address


def _wanted(events: list, category: str | None) -> list:
    return [e for e in events if e.category == category] if category else events


def _groups(events: list, view: str, start: date, end: date) -> list:
    """The list beside the month: [(key, day or None, [events])]."""
    events = sorted(events, key=lambda e: e.sort_key)
    if view == 'day':
        return [('day', start, events)] if events else []
    # Over a longer time a recurring reminder is one row, not one for every date
    rules = {e.row.id: e for e in reversed(events) if e.kind == 'reminder' and e.repeating}
    groups = [('repeating', None, sorted(rules.values(), key=lambda e: e.title.casefold()))] if rules else []
    days = {}
    for event in events:
        if event.kind != 'reminder' or not event.repeating:
            days.setdefault(max(event.day, start), []).append(event)
    return groups + [('day', day, rows) for day, rows in sorted(days.items())]


def _coming_up(day: date) -> list:
    """The next few things after the chosen day, each recurring reminder once."""
    start, end = day + timedelta(days=1), day + timedelta(days=COMING_UP_DAYS)
    events = [e for e in reminders_between(start, end) if e.day >= start]
    for rule in RecurringReminder.query:
        # One that is on the chosen day is on the list already
        first = first_on_or_after(rule, day)
        if first and start <= first <= end:
            events.append(rule_event(rule, first))
    return sorted(events, key=lambda e: e.sort_key)[:COMING_UP_ROWS]


def _search(query: str, category: str | None, today: date) -> list:
    """Reminders of any date with the text in their title, description or creator."""
    def matches(model):
        like = '%' + query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        return db.or_(*(column.ilike(like, escape='\\') for column in (model.title, model.description, model.creator)))

    singles = live_reminders().filter(matches(Reminder)).order_by(Reminder.date.desc()).limit(SEARCH_LIMIT)
    rules = [rule_event(r, first_on_or_after(r, today) or r.start_date or today)
             for r in RecurringReminder.query.filter(matches(RecurringReminder))]
    found = [('repeating', None, _wanted(rules, category)), ('found', None, _wanted([reminder_event(r) for r in singles], category))]
    return [group for group in found if group[2]]


# The add and edit form

def _open_form(day: date) -> SimpleNamespace | None:
    """The form the address asks for: ?add, ?edit=ID (a reminder) or ?rule=ID (a recurring one)."""
    reminder, rule = None, None
    if number_arg('edit'):
        reminder = db.session.get(Reminder, number_arg('edit'))
        if reminder is None or reminder.deleted_at is not None:
            return None
    elif number_arg('rule'):
        rule = db.session.get(RecurringReminder, number_arg('rule'))
        if rule is None:
            return None
    elif 'add' not in request.args:
        return None
    source = reminder or rule
    interval, unit = rule_interval_unit(rule) if rule else (1, 'week')
    return SimpleNamespace(
        id=reminder.id if reminder else None,
        rule_id=rule.id if rule else None,
        owner=source.creator if source else None,
        title=source.title if source else '',
        description=source.description if source else '',
        category=source.category if source else None,
        date=(source.start_date or getattr(source, 'date', None) or day) if source else day,
        time=(getattr(source, 'start_time', None) or source.time or '') if source else '',
        end_date=reminder.end_date if reminder else None,
        end_time=(reminder.end_time or '') if reminder else '',
        repeats=rule is not None,
        interval=interval,
        unit=unit,
        until=rule.end_date if rule else None,
        started=bool(rule and rule_has_past(rule)),
    )


def _typed_form() -> SimpleNamespace:
    fields = request.form
    interval = fields.get('interval', type=int) or 1
    unit = fields.get('unit')
    return SimpleNamespace(
        id=fields.get('id', type=int), rule_id=fields.get('rule_id', type=int), owner=None,
        title=sanitize_text(fields.get('title')), description=sanitize_html(fields.get('description')),
        category=_clean_category(fields.get('category')), date=parse_date(fields.get('date')),
        time=_parse_time_param(fields.get('time')), end_date=parse_date(fields.get('end_date')),
        end_time=_parse_time_param(fields.get('end_time')), repeats=bool(fields.get('repeats')),
        interval=min(max(interval, 1), 999), unit=unit if unit in UNITS else 'week', until=parse_date(fields.get('until')),
        started=False,
    )


def _save():
    """Add or change a reminder. Turning "Repeats" on or off swaps a reminder for a recurring one, or back."""
    form = _typed_form()
    user = sanitize_text(request.form.get('user'))
    reminder = live_reminder_or_404(form.id) if form.id else None
    rule = db.get_or_404(RecurringReminder, form.rule_id) if form.rule_id and not reminder else None
    source = reminder or rule
    if source is not None:
        form.owner = source.creator
        form.started = bool(rule and rule_has_past(rule))
        if not can_modify(user, source.creator):
            flash(_('Only the person who added a reminder, or the admin, can change it.'), 'error')
            return back_to('main.calendar_page', *_VIEW)

    problem = None
    if not form.title or not form.date:
        problem = _('Date and title are required for reminders.')
    elif form.repeats:
        if form.until and form.until < form.date:
            problem = _('The last date cannot be before the first one.')
    else:
        problem = _validate_range(form.date, form.time, form.end_date, form.end_time)[1]
    if problem:
        flash(problem, 'error')
        form.date = form.date or date.today()
        return _render(form)

    creator = source.creator if source is not None else user
    if form.repeats and rule is not None:
        answer = change_reminder_rule(rule, {
            'title': form.title, 'description': form.description, 'time': form.time, 'category': form.category,
            'interval': form.interval, 'unit': form.unit, 'start_date': form.date.isoformat(),
            'end_date': form.until.isoformat() if form.until else None})
        if not answer['ok']:
            flash(answer['error'], 'error')
            return _render(form)
        flash_undo(answer.get('undo_token'), _('Recurring reminder updated from today. Earlier dates are unchanged.')
                   if answer['split'] else _('Recurring reminder updated.'))
        return back_to('main.calendar_page', *_VIEW)

    if form.repeats:
        db.session.add(RecurringReminder(
            title=form.title, description=form.description, creator=creator, interval=form.interval, unit=form.unit,
            time=form.time, category=form.category, start_date=form.date, end_date=form.until, effective_from=form.date))
        db.session.commit()
        if reminder is not None:
            trash_reminder(reminder, user)
    elif reminder is not None:
        _change_reminder(reminder, form)
    else:
        save_one_off_reminder(form.date, form.time, form.end_date, form.end_time, _all_day(form), form.title,
                              form.description, creator, form.category, None)
        if rule is not None:
            trash_reminder_rule(rule, user)
    flash(_('Reminder updated.') if source is not None else _('Reminder added.'), 'success')
    return back_to('main.calendar_page', 'view', date=form.date)


def _all_day(form) -> bool:
    return not form.time and not form.end_date and not form.end_time


def _change_reminder(reminder: Reminder, form: SimpleNamespace) -> None:
    reminder.title, reminder.description, reminder.category = form.title, form.description, form.category
    reminder.date = reminder.start_date = form.date
    reminder.time = reminder.start_time = form.time
    reminder.end_date, reminder.end_time, reminder.all_day = form.end_date, form.end_time, _all_day(form)
    db.session.commit()


# Changes from a row

def _own_reminder(reminder_id: int) -> tuple:
    """(the reminder, who asks), after checking that they may change it; the reminder is None when not."""
    reminder = live_reminder_or_404(reminder_id)
    user = sanitize_text(request.form.get('user'))
    if can_modify(user, reminder.creator):
        return reminder, user
    flash(_('Only the person who added a reminder, or the admin, can change it.'), 'error')
    return None, user


def _back():
    """Home and the calendar both have these buttons."""
    if came_from('main.index'):
        return back_to('main.index', *HOME_VIEW)
    return back_to('main.calendar_page', *_VIEW)


@main_bp.route('/calendar/done/<int:reminder_id>', methods=['POST'])
def toggle_reminder(reminder_id):
    """Tick a reminder off, or take the tick back (done=0)."""
    reminder, _user = _own_reminder(reminder_id)
    if reminder is not None:
        before = {'id': reminder.id, 'timestamp': stamp(reminder),
                  'completed_at': reminder.completed_at.isoformat() if reminder.completed_at else None}
        done = request.form.get('done') != '0'
        if done != bool(reminder.completed_at):
            reminder.completed_at = utcnow() if done else None
            db.session.commit()
            name = plain(reminder.title)
            offer_undo('reminder_done', before, _('%(title)s done.', title=name) if done else _('%(title)s is open again.', title=name))
    return _back()


@restorer('reminder_done')
def _restore_reminder_done(payload: dict) -> None:
    reminder = db.session.get(Reminder, payload['id'])
    if reminder is None or stamp(reminder) != payload['timestamp']:
        return
    reminder.completed_at = datetime.fromisoformat(payload['completed_at']) if payload['completed_at'] else None


@main_bp.route('/calendar/move/<int:reminder_id>', methods=['POST'])
def move_reminder(reminder_id):
    """Dropped on another day: the whole reminder moves, a longer one keeps its length."""
    day = parse_date(request.form.get('date')) or abort(400)
    reminder, _user = _own_reminder(reminder_id)
    if reminder is not None:
        moved = day - (reminder.start_date or reminder.date)
        reminder.date = reminder.start_date = day
        if reminder.end_date:
            reminder.end_date += moved
        db.session.commit()
        flash(_('Reminder moved.'), 'success')
    return back_to('main.calendar_page', *_VIEW)


@main_bp.route('/calendar/delete/<int:reminder_id>', methods=['POST'])
def delete_reminder(reminder_id):
    reminder, user = _own_reminder(reminder_id)
    if reminder is not None:
        trash_reminder(reminder, user, _('%(title)s moved to the trash.', title=plain(reminder.title)))
    return back_to('main.calendar_page', *_VIEW)


@main_bp.route('/calendar/rule/delete/<int:rule_id>', methods=['POST'])
def delete_recurring_reminder(rule_id):
    rule = db.get_or_404(RecurringReminder, rule_id)
    user = sanitize_text(request.form.get('user'))
    if not can_modify(user, rule.creator):
        flash(_('Only the person who added a reminder, or the admin, can change it.'), 'error')
        return back_to('main.calendar_page', *_VIEW)
    # One that has ended already has only past dates left, so deleting it means those
    ended = bool(rule.end_date and rule.end_date < date.today())
    answer = delete_reminder_rule(rule, user, everything=ended)
    flash_undo(answer['undo_token'], _('Recurring reminder ended. Earlier dates were kept.') if answer['ended']
               else _('Recurring reminder moved to the trash.'))
    return back_to('main.calendar_page', *_VIEW)


@main_bp.route('/calendar/delete_bulk', methods=['POST'])
def delete_reminders_bulk():
    user = sanitize_text(request.form.get('user', ''))
    tokens = []
    for rid in valid_ids(part for value in request.form.getlist('ids') for part in value.split(',')):
        reminder = db.session.get(Reminder, rid)
        if reminder is not None and can_modify(user, reminder.creator):
            token = trash_reminder(reminder, user, commit=False)
            if token:
                tokens.append(token)
    if tokens:
        offer_batch_undo(tokens, ngettext('Moved %(num)s reminder to trash.', 'Moved %(num)s reminders to trash.', len(tokens)))
    else:
        flash(_('No reminders were deleted. Pick your own first.'), 'error')
    return back_to('main.calendar_page', 'date', 'month', 'view', 'cat', 'q')

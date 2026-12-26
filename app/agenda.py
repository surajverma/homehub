"""What is coming up in the household, from every module that has dates.

The Home page ("Up next" and the small calendar) and the Calendar page read it here, so a reminder, a chore,
an expiry date or a recurring expense is found, named and sorted the same way in both.
"""
import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from babel.dates import get_day_names
from flask import current_app
from sqlalchemy import func

from .blueprints.chores import _ensure_current_recurring_chores, chores_on_home, recurring_chore_ticked
from .blueprints.dashboard import live_reminders
from .blueprints.expenses import _rule_first_date, _rule_next_date
from .i18n import active_language
from .models import Chore, ExpiryItem, RecurringChore, RecurringExpense, RecurringReminder, Reminder, db
from .pages import feature_on
from .recurrence import first_on_or_after, occurrences_between

UP_NEXT_DAYS = 7
# Reminders and expired food from longer ago are left to their own pages: many households never tick
# reminders off, and years of them must not fill the Home page
OVERDUE_DAYS = 7
UP_NEXT_ROWS = 6


@dataclass
class Event:
    kind: str              # reminder, chore, expiry or money
    row: object            # the stored record; for something that repeats, its rule
    title: str
    day: date | None       # its (first) day; None for a chore without a due date
    last_day: date | None = None
    time: str = ''         # "17:30"; empty for the whole day
    owner: str = ''
    category: str | None = None
    repeating: bool = False
    ticked: bool = False   # a recurring chore whose current round is done: it waits for its next date

    @property
    def sort_key(self) -> tuple:
        return self.day or date.max, self.time or '', self.title.casefold(), self.row.id

    def covers(self, day: date) -> bool:
        return self.day <= day <= (self.last_day or self.day)


def reminder_event(r: Reminder) -> Event:
    first = r.start_date or r.date
    return Event('reminder', r, r.title, first, max(r.end_date or first, first), r.start_time or r.time or '',
                 r.creator or '', r.category)


def rule_event(rule: RecurringReminder, day: date) -> Event:
    return Event('reminder', rule, rule.title, day, day, rule.time or '', rule.creator or '', rule.category, repeating=True)


def _chore(chore: Chore, today: date) -> Event:
    rule = db.session.get(RecurringChore, chore.recurring_id) if chore.recurring_id else None
    return Event('chore', chore, chore.description, chore.due_date, chore.due_date, owner=chore.creator or '',
                 repeating=chore.recurring_id is not None, ticked=rule is not None and recurring_chore_ticked(chore, rule, today))


def reminders_between(start: date, end: date, done: bool = False) -> list:
    """One-off reminders with a day in the window; the ones ticked off with ``done``."""
    first_day = func.coalesce(Reminder.start_date, Reminder.date)
    query = live_reminders().filter(first_day <= end, func.coalesce(Reminder.end_date, first_day) >= start)
    query = query.filter(Reminder.completed_at.isnot(None) if done else Reminder.completed_at.is_(None))
    return sorted((reminder_event(r) for r in query), key=lambda e: e.sort_key)


def repeating_reminders_between(start: date, end: date) -> list:
    """Every date of the recurring reminders in the window."""
    return [rule_event(rule, day) for rule in RecurringReminder.query for day in occurrences_between(rule, start, end)]


def chores_between(start: date, end: date) -> list:
    if not feature_on('chores'):
        return []
    today = date.today()
    _ensure_current_recurring_chores(today)
    return [_chore(c, today) for c in Chore.query.filter(Chore.done.is_(False), Chore.due_date.between(start, end))]


def up_next(today: date, person: str | None = None) -> list:
    """Everything for the Home page's Up next: overdue, the next days, then chores without a date.

    Something that repeats is there once, on its next date, so a daily reminder does not fill the list.
    With ``person``, only what belongs to them.
    """
    until = today + timedelta(days=UP_NEXT_DAYS)
    since = today - timedelta(days=OVERDUE_DAYS)
    events = reminders_between(since, until)
    for rule in RecurringReminder.query:
        day = first_on_or_after(rule, today)
        if day and day <= until:
            events.append(rule_event(rule, day))
    if feature_on('chores') and chores_on_home():
        _ensure_current_recurring_chores(today)
        events += [_chore(c, today) for c in Chore.query.filter(Chore.done.is_(False)) if not c.due_date or c.due_date <= until]
    if feature_on('expiry_tracker'):
        events += [Event('expiry', item, item.name, item.expiry_date, item.expiry_date, owner=item.creator or '')
                   for item in ExpiryItem.query.filter(ExpiryItem.expiry_date.between(since, until))]
    if feature_on('expense_tracker'):
        events += _recurring_expenses(today, until)
    if person:
        events = [e for e in events if e.owner == person]
    return sorted(events, key=lambda e: e.sort_key)


def _recurring_expenses(today: date, until: date) -> list:
    """The next date of every recurring expense, when it is not on the expenses page yet."""
    events = []
    for rule in RecurringExpense.query:
        last = rule.last_generated_date
        day = _rule_next_date(rule, last, today) if last and last >= (rule.start_date or last) else _rule_first_date(rule, today)
        while day < today:
            day = _rule_next_date(rule, day, today)
        if day <= until and (not rule.end_date or day <= rule.end_date):
            events.append(Event('money', rule, rule.title, day, day, owner=rule.creator or '',
                                category=rule.category, repeating=True))
    return events


def day_groups(events: list, today: date) -> list:
    """Up next in its groups: [(key, day or None, [events])], the empty ones left out."""
    def group(event):
        if event.day is None:
            return 'any'
        if (event.last_day or event.day) < today:
            return 'overdue'
        return {0: 'today', 1: 'tomorrow'}.get(max(0, (event.day - today).days), 'later')

    groups = {key: [] for key in ('overdue', 'today', 'tomorrow', 'later', 'any')}
    for event in events:
        groups[group(event)].append(event)
    days = {'today': today, 'tomorrow': today + timedelta(days=1)}
    return [(key, days.get(key), rows) for key, rows in groups.items() if rows]


# Month grids

def first_weekday() -> int:
    """The day a week starts on (0 is Monday), from reminders > calendar_start_day in config.yml."""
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


def by_day(events: list, start: date, end: date) -> dict:
    """{day: [events]} for every day of the window; one over several days is on each of them."""
    days = {start + timedelta(days=i): [] for i in range((end - start).days + 1)}
    for event in sorted(events, key=lambda e: e.sort_key):
        day = max(event.day, start)
        while day <= min(event.last_day or event.day, end):
            days[day].append(event)
            day += timedelta(days=1)
    return days


def month_of(day: date, step: int = 0) -> date:
    """The first of the month ``day`` is in, or of one ``step`` months away. Kept within the years a
    calendar has a use for, so an odd address cannot ask for a month that does not exist."""
    index = min(max(day.year * 12 + day.month - 1 + step, 1900 * 12), 2200 * 12)
    return date(index // 12, index % 12 + 1, 1)

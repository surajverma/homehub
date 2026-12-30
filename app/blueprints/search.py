"""Search across everything the household has saved.

It only reads. Deleted things are not found: they are in the Trash, which has its own table. A module that is
switched off in config.yml is left out, like everywhere else.
"""
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from functools import partial

from babel.lists import format_list
from flask import current_app, render_template, request, url_for
from flask_babel import gettext as _

from ..agenda import reminder_event, rule_event
from ..blueprints import main_bp
from ..expense_view import money
from ..i18n import active_language
from ..models import (Chore, ExpenseEntry, ExpiryItem, File, Note, Recipe, RecurringExpense, RecurringReminder, Reminder,
                      ShoppingItem, db)
from ..pages import DONE_PAGE_SIZE, day_name, feature_on, full_date, plain, repeats, stored_tags, time_of_day
from ..recurrence import first_on_or_after
from ..trash import N_
from .dashboard import live_reminders
from .expenses import _load_expense_settings

QUERY_LENGTH = 100
# Rows of each kind in the search box, on the search page, and there after "Show all"
BOX_ROWS = 3
FEW_ROWS = 5
MANY_ROWS = 100
EXCERPT_LENGTH = 160
HTML_TAG = re.compile(r'<[^>]*>')


@dataclass
class Found:
    """One row of the results."""
    title: str
    href: str
    note: str = ''        # the text around the words, when they are not in the title
    when: str = ''
    repeats: str = ''
    amount: str = ''
    owner: str = ''
    tags: str = '[]'
    done: bool = False
    new_tab: bool = False


class Words:
    """What was typed: every word has to be somewhere in a record, in any order, as part of a word or whole."""

    def __init__(self, query: str):
        words = sorted(set(_same_form(query).split()), key=len, reverse=True)
        self.patterns = [re.compile(re.escape(word), re.IGNORECASE) for word in words]
        self.any = re.compile('|'.join(re.escape(word) for word in words), re.IGNORECASE)

    def __bool__(self) -> bool:
        return bool(self.patterns)

    def match(self, *texts: str) -> bool:
        return all(any(pattern.search(text) for text in texts) for pattern in self.patterns)

    def excerpt(self, text: str) -> str:
        """The piece of a long text that has the first of the words in it."""
        text = ' '.join(text.split())
        if len(text) <= EXCERPT_LENGTH:
            return text
        first = self.any.search(text)
        start = max(0, first.start() - EXCERPT_LENGTH // 4) if first else 0
        # From the start of a word, unless that would cut off what was found
        if start:
            space = text.find(' ', start)
            start = space + 1 if 0 <= space < first.start() else start
        end = start + EXCERPT_LENGTH
        return ('…' if start else '') + text[start:end].rstrip() + ('…' if end < len(text) else '')

    def note(self, title: str, *texts: str) -> str:
        """Where the words are when the title does not have them all."""
        if self.match(title):
            return ''
        return next((self.excerpt(text) for text in texts if self.any.search(text)), '')

    def parts(self, text: str) -> list:
        """``text`` in pieces, [(piece, is it one of the words)], for the template to mark."""
        pieces, end = [], 0
        for found in self.any.finditer(text):
            pieces += [(text[end:found.start()], False), (found.group(), True)]
            end = found.end()
        return [piece for piece in [*pieces, (text[end:], False)] if piece[0]]


def _same_form(text: str) -> str:
    """An accented letter can be stored as one character or as two; compare them in one form."""
    return unicodedata.normalize('NFC', text)


def _text(value) -> str:
    return _same_form(plain(value))


def _rich_text(value) -> str:
    """The words of a recipe, without its formatting."""
    return _text(HTML_TAG.sub(' ', value or ''))


def _tags_text(raw) -> str:
    return ' '.join(_text(tag) for tag in stored_tags(raw))


# One function for each kind of record. It returns, in the order to show them, a function for every match that
# builds its row: of the hundreds that may match, only the rows on the page are built.

def _rows(*columns, order: tuple):
    return db.session.execute(db.select(*columns).order_by(*order))


def _coming_first(rows: list, last_day) -> list:
    """What is still to come, soonest first, then what is past, latest first."""
    today = date.today()
    ahead = [row for row in rows if (last_day(row) or today) >= today]
    past = [row for row in rows if (last_day(row) or today) < today]
    return sorted(ahead, key=lambda row: last_day(row) or date.max) + sorted(past, key=last_day, reverse=True)


def _reminders(words: Words) -> list:
    today = date.today()
    events = [reminder_event(r) for r in live_reminders() if words.match(_text(r.title), _text(r.description))]
    events += [rule_event(r, first_on_or_after(r, today) or r.end_date or r.start_date or today)
               for r in RecurringReminder.query if words.match(_text(r.title), _text(r.description))]

    def row(event) -> Found:
        title, done = _text(event.title), not event.repeating and event.row.completed_at is not None
        return Found(
            title=title,
            href=url_for('main.calendar_page', date=event.day,
                         _anchor=f"{'done' if done else 'day'}-reminder-{'r' if event.repeating else ''}{event.row.id}"),
            note=words.note(title, _text(event.row.description)),
            when=', '.join(filter(None, [day_name(event.day), time_of_day(event.time)])),
            repeats=repeats(event.row) if event.repeating else '',
            owner=event.owner,
            done=done,
        )
    return [partial(row, event) for event in _coming_first(events, lambda e: e.last_day)]


def _notes(words: Words) -> list:
    def row(note) -> Found:
        return Found(title=words.excerpt(_text(note.content)), owner=note.creator,
                     href=url_for('main.notes', _anchor=f'note-{note.id}'))
    return [partial(row, note) for note in _rows(Note.id, Note.content, Note.creator, order=(Note.timestamp.desc(),))
            if words.match(_text(note.content))]


def _files(words: Words) -> list:
    def row(file) -> Found:
        return Found(title=file.filename, owner=file.creator, new_tab=True,
                     href=url_for('main.preview_file', filename=file.disk_name))
    return [partial(row, file) for file in File.query.order_by(File.upload_time.desc()) if words.match(_same_form(file.filename))]


def _finished_view(position: int) -> dict:
    """What makes the shopping list or the chores page show enough finished rows to have this one on it."""
    pages = position // DONE_PAGE_SIZE + 1
    return {'show': pages * DONE_PAGE_SIZE} if pages > 1 else {}


def _shopping(words: Words) -> list:
    def row(item, position) -> Found:
        return Found(title=_text(item.item), owner=item.creator, tags=item.tags, done=bool(item.checked),
                     href=url_for('main.shopping', _anchor=f'item-{item.id}', **_finished_view(position)))
    columns = ShoppingItem.id, ShoppingItem.item, ShoppingItem.tags, ShoppingItem.creator, ShoppingItem.checked
    return _open_then_done(_rows(*columns, order=(ShoppingItem.timestamp.desc(),)), lambda item: item.checked,
                           lambda item: words.match(_text(item.item), _tags_text(item.tags)), row)


def _chores(words: Words) -> list:
    def row(chore, position) -> Found:
        return Found(title=_text(chore.description), owner=chore.creator, tags=chore.tags, done=bool(chore.done),
                     when=day_name(chore.due_date) if not chore.done else '',
                     href=url_for('main.chores', _anchor=f'chore-{chore.id}', **_finished_view(position)))
    columns = Chore.id, Chore.description, Chore.tags, Chore.creator, Chore.done, Chore.due_date
    return _open_then_done(_rows(*columns, order=(Chore.timestamp.desc(),)), lambda chore: chore.done,
                           lambda chore: words.match(_text(chore.description), _tags_text(chore.tags)), row)


def _open_then_done(rows, is_done, matches, row) -> list:
    """The matches that are still open, then the finished ones with their place among all that are finished."""
    rows = list(rows)
    still_open = [partial(row, r, 0) for r in rows if not is_done(r) and matches(r)]
    done = enumerate(r for r in rows if is_done(r))
    return still_open + [partial(row, r, position) for position, r in done if matches(r)]


def _recipes(words: Words) -> list:
    in_title, elsewhere = [], []

    def row(recipe) -> Found:
        title = _text(recipe.title)
        return Found(title=title, owner=recipe.creator, tags=recipe.tags,
                     note=words.note(title, _rich_text(recipe.ingredients), _rich_text(recipe.instructions)),
                     href=url_for('main.recipes', open=recipe.id, _anchor=f'recipe-{recipe.id}'))
    for recipe in Recipe.query.order_by(Recipe.timestamp.desc()):
        if words.match(_text(recipe.title)):
            in_title.append(partial(row, recipe))
        elif words.match(_text(recipe.title), _rich_text(recipe.ingredients), _rich_text(recipe.instructions),
                         _tags_text(recipe.tags)):
            elsewhere.append(partial(row, recipe))
    return in_title + elsewhere


def _expiry(words: Words) -> list:
    def row(item) -> Found:
        return Found(title=_text(item.name), when=full_date(item.expiry_date), owner=item.creator,
                     href=url_for('main.expiry', _anchor=f'item-{item.id}'))
    columns = ExpiryItem.id, ExpiryItem.name, ExpiryItem.expiry_date, ExpiryItem.creator
    found = [item for item in _rows(*columns, order=(ExpiryItem.id,)) if words.match(_text(item.name))]
    return [partial(row, item) for item in _coming_first(found, lambda i: i.expiry_date)]


def _expenses(words: Words) -> list:
    """Expenses, newest first. The days of a recurring expense are found as that one expense, not one by one."""
    settings = _load_expense_settings()

    def matches(expense) -> bool:
        return words.match(_text(expense.title), _text(expense.category))

    def rule_row(rule) -> Found:
        quantity = 1 if rule.default_quantity is None else rule.default_quantity
        return Found(title=_text(rule.title), note=words.note(_text(rule.title), _text(rule.category)),
                     repeats=_('Repeats'), amount=money((rule.unit_price or 0) * quantity, settings), owner=rule.creator,
                     href=url_for('main.recurring_expenses_page', _anchor=f'rule-{rule.id}'))

    def entry_row(entry) -> Found:
        day = entry.date
        return Found(title=_text(entry.title), note=words.note(_text(entry.title), _text(entry.category)),
                     when=day_name(day), amount=money(entry.amount, settings), owner=entry.payer,
                     href=url_for('main.expenses', y=day.year, m=day.month, sel=day, _anchor=f'entry-{entry.id}'))
    rules = [rule for rule in RecurringExpense.query.order_by(RecurringExpense.title) if matches(rule)]
    shown = {rule.id for rule in rules}
    e = ExpenseEntry
    entries = _rows(e.id, e.title, e.category, e.date, e.amount, e.payer, e.recurring_id, e.skipped,
                    order=(e.date.desc(), e.id.desc()))
    return [partial(rule_row, rule) for rule in rules] + [
        partial(entry_row, entry) for entry in entries
        if not entry.skipped and entry.recurring_id not in shown and matches(entry)]


# (key in the address, its line in feature_toggles, label, icon, colour, function), in the order of the sidebar
KINDS = (
    ('calendar', 'calendar', N_('Calendar'), 'fa-calendar-days', '--kind-reminder', _reminders),
    ('notes', 'notes', N_('Notes'), 'fa-note-sticky', '--chart-8', _notes),
    ('files', 'shared_cloud', N_('Shared Cloud'), 'fa-cloud', '--chart-other', _files),
    ('shopping', 'shopping_list', N_('Shopping'), 'fa-cart-shopping', '--chart-6', _shopping),
    ('chores', 'chores', N_('Chores'), 'fa-list-check', '--kind-chore', _chores),
    ('recipes', 'recipes', N_('Recipes'), 'fa-utensils', '--chart-2', _recipes),
    ('expiry', 'expiry_tracker', N_('Expiry'), 'fa-hourglass-half', '--kind-expiry', _expiry),
    ('expenses', 'expense_tracker', N_('Expenses'), 'fa-wallet', '--kind-money', _expenses),
)


@main_bp.route('/search')
def search():
    """The search page; with ?box=1 only its results, for the search box over the other pages (_search_box.html)."""
    query = ' '.join((request.args.get('q') or '').split())[:QUERY_LENGTH]
    words = Words(query)
    kinds = [kind for kind in KINDS if feature_on(kind[1])]
    only = request.args.get('in')
    if only not in {kind[0] for kind in kinds}:
        only = None
    boxed = request.args.get('box') == '1'
    limit = MANY_ROWS if only else BOX_ROWS if boxed else FEW_ROWS
    groups = []
    for key, _feature, label, icon, colour, find in kinds if words else ():
        if only and key != only:
            continue
        found = find(words)
        if found:
            groups.append({'key': key, 'label': _(label), 'icon': icon, 'colour': colour, 'total': len(found),
                           'rows': [build() for build in found[:limit]]})
    return render_template(
        '_search_results.html' if boxed else 'search.html',
        boxed=boxed,
        config=current_app.config['HOMEHUB_CONFIG'],
        query=query, words=words, groups=groups, only=only,
        places=format_list([_(kind[2]) for kind in kinds], locale=active_language()) if kinds else '',
    )

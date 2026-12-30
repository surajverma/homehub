from flask import render_template, request, redirect, url_for, flash, jsonify, current_app, Response
from datetime import datetime, date, timedelta
import calendar as _calendar
import csv
import hashlib
import io
import json
import math
from types import SimpleNamespace
from ..models import db, RecurringExpense, ExpenseEntry, ExpenseBudget, UndoStash, parse_split
from ..security import sanitize_text
from ..blueprints import main_bp
from ..admin import is_admin, can_modify
from ..expense_view import (SORTS, UNCATEGORISED, category_colours, category_rows, day_chart, entry_filter, entry_groups,
                            money, people_rows, short_money)
from ..pages import (back_to, date_arg, day_name, month_of, month_weeks, number_arg, parse_date, plain, plain_number, stored_tags,
                     weekday_names)
from ..recurrence import serialized
from ..undo import (RestoreConflict, delete_exactly, may_restore, offer_batch_undo, offer_undo, restore_row, restore_stash, restorer,
                    row_to_dict, valid_ids,
                    same_record, stamp, stash_undo, trash_info, trash_row)
import bleach
from flask_babel import gettext as _, ngettext

main_bp.add_app_template_filter(money)  # {{ 7020|money(settings) }}


def _fraction_factor_precision(value) -> int:
    try:
        factor = int(value)
    except Exception:
        return 2
    if factor <= 1:
        return 0
    precision = 0
    while factor % 10 == 0:
        factor //= 10
        precision += 1
    return precision if factor == 1 else 2


def _rule_next_date(r: RecurringExpense, d: date, today: date) -> date:
    if r.frequency == 'daily':
        return d + timedelta(days=1)
    if r.frequency == 'weekly':
        return d + timedelta(weeks=1)
    ny = d.year + (1 if d.month == 12 else 0)
    nm = 1 if d.month == 12 else d.month + 1
    mode = getattr(r, 'monthly_mode', 'day_of_month') or 'day_of_month'
    if mode == 'calendar':
        return date(ny, nm, 1)
    # A rule split from a 31st rule may start on a shortened month end; anchor_day takes it back to the 31st
    base_day = max((r.start_date or today).day, getattr(r, 'anchor_day', None) or 0)
    last_dom = _calendar.monthrange(ny, nm)[1]
    return date(ny, nm, min(base_day, last_dom))


def _rule_first_date(r: RecurringExpense, today: date) -> date:
    start = r.start_date or today
    if r.frequency == 'monthly':
        mode = getattr(r, 'monthly_mode', 'day_of_month') or 'day_of_month'
        if mode == 'calendar' and start.day != 1:
            ny = start.year + (1 if start.month == 12 else 0)
            nm = 1 if start.month == 12 else start.month + 1
            return date(ny, nm, 1)
    return start


def _rule_occurrences(r: RecurringExpense, until: date, today: date | None = None):
    """Yield every scheduled date of a rule from its start up to `until` (inclusive)."""
    today = today or date.today()
    d = _rule_first_date(r, today)
    while d <= until and (not r.end_date or d <= r.end_date):
        yield d
        d = _rule_next_date(r, d, today)


def _split_schedule(r: RecurringExpense, values: dict, split_start: date, today: date) -> tuple:
    """(start date, anchor day) for the rule a split creates from ``split_start``.

    With its start date left as it was, the new rule carries on the old schedule (its new frequency counted
    from the old start): a weekly rule keeps its weekday and a monthly one its day of the month, even when its
    first date from ``split_start`` is a shortened month end (a 31st rule split in November starts on Nov 30
    and still bills Dec 31). A new start date sets its own day, as before.

    FormError when the new rule would end before its first scheduled date: starting it on the split date
    instead would bill a day that was never scheduled. _parse_rule_edit calls this before anything changes.
    """
    chosen = values.get('start_date')
    if chosen and chosen > split_start:
        return chosen, None
    origin = chosen or split_start
    anchor = getattr(r, 'anchor_day', None) if origin == r.start_date else None
    schedule = RecurringExpense(frequency=values.get('frequency'), monthly_mode=values.get('monthly_mode'),
                                start_date=origin, anchor_day=anchor)
    # Every frequency has a date within the next two months
    first = next((d for d in _rule_occurrences(schedule, split_start + timedelta(days=62), today)
                  if d >= split_start), None)
    end = values.get('end_date')
    if first is None or (end and first > end):
        raise FormError(_('No scheduled date falls between %(start)s and %(end)s. Pick a later end date or a new start date.',
                          start=split_start, end=end))
    day = max(origin.day, anchor or 0)
    monthly = schedule.frequency == 'monthly' and (schedule.monthly_mode or 'day_of_month') == 'day_of_month'
    return first, (day if monthly and day > first.day else None)


def _rule_occurs_on(r: RecurringExpense, target: date) -> bool:
    return any(d == target for d in _rule_occurrences(r, target))


@serialized
def _generate_recurring_entries_until(today: date | None = None) -> None:
    today = today or date.today()
    recs = RecurringExpense.query.all()
    for r in recs:
        # Generate from rule start date; don't clamp to effective_from so rule owns entire range
        start = r.start_date or today
        last = r.last_generated_date
        if last is None or (last and last < start):
            d = _rule_first_date(r, today)
        else:
            d = _rule_next_date(r, last, today)

        while d <= today and (not r.end_date or d <= r.end_date):
            exists = ExpenseEntry.query.filter_by(date=d, recurring_id=r.id).first()
            if not exists:
                db.session.add(_entry_from_rule(r, d))
            r.last_generated_date = d
            d = _rule_next_date(r, d, today)
    db.session.commit()


def _entry_from_rule(r: RecurringExpense, d: date) -> ExpenseEntry:
    qty = r.default_quantity or 1.0
    return ExpenseEntry(
        date=d,
        title=r.title,
        category=getattr(r, 'category', None),
        unit_price=r.unit_price,
        quantity=qty,
        amount=(r.unit_price or 0.0) * qty,
        payer=r.creator,
        created_by=r.creator,
        recurring_id=r.id,
        split_with=getattr(r, 'split_with', None),
    )


def _skipped_dates(rule_id: int, after: date) -> set:
    """Dates of skipped entries for a rule on or after `after`, so rebuilds can keep them skipped."""
    rows = ExpenseEntry.query.filter(
        ExpenseEntry.recurring_id == rule_id,
        ExpenseEntry.date >= after,
        ExpenseEntry.skipped.is_(True),
    ).all()
    return {e.date for e in rows}


def _reapply_skips(rule_id: int, dates: set) -> None:
    if not dates:
        return
    ExpenseEntry.query.filter(
        ExpenseEntry.recurring_id == rule_id,
        ExpenseEntry.date.in_(list(dates)),
    ).update({ExpenseEntry.skipped: True}, synchronize_session=False)
    db.session.commit()


def entry_owner(e: ExpenseEntry) -> str:
    """Who may change an entry besides the admin: whoever entered it, or the payer on rows from before that was kept."""
    return e.created_by or e.payer or ''


def trash_expense_entry(entry: ExpenseEntry, deleted_by: str, message: str | None = None, commit: bool = True) -> str | None:
    """Move an entry to the trash (restorable for 7 days). Commits.

    A recurring day keeps which rule it came from, so a restore can tell whether that rule is still there.
    """
    rule = db.session.get(RecurringExpense, entry.recurring_id) if entry.recurring_id else None
    extra = {'rule': {'id': rule.id, 'uid': rule.uid, 'timestamp': stamp(rule), 'title': rule.title}} if rule else {}
    label = f"{entry.title} ({entry.date.isoformat()})" if entry.date else entry.title
    return trash_row('expense_entry', entry, trash_info('expenses', label, entry_owner(entry), deleted_by), message, extra,
                     commit=commit)


def _rule_by_identity(ref: dict) -> RecurringExpense | None:
    """The rule ``ref`` names, wherever it is now: by its uid, which survives a new id and a new title.

    Days trashed before rules had a uid fall back to the id with the rule's creation time.
    """
    if ref.get('uid'):
        return RecurringExpense.query.filter_by(uid=ref['uid']).first()
    rule = db.session.get(RecurringExpense, ref['id'])
    if rule is not None and stamp(rule) == ref.get('timestamp'):
        return rule
    if not ref.get('timestamp'):
        return None
    created = datetime.fromisoformat(ref['timestamp'])
    return RecurringExpense.query.filter_by(timestamp=created).order_by(RecurringExpense.id.desc()).first()


def _same_rule(rule_data: dict, ref: dict) -> bool:
    if ref.get('uid'):
        return rule_data.get('uid') == ref['uid']
    return rule_data.get('id') == ref.get('id') and rule_data.get('timestamp') == ref.get('timestamp')


def _rule_lineage(uid: str) -> list:
    """Ids of the rule with ``uid`` and of every rule split from it since, however often."""
    uids, frontier = {uid}, [uid]
    while frontier:
        found = {r.uid for r in RecurringExpense.query.filter(RecurringExpense.previous_uid.in_(frontier)).all()}
        frontier = list(found - uids)
        uids |= found
    return [r.id for r in RecurringExpense.query.filter(RecurringExpense.uid.in_(uids)).all()]


def _refuse_if_billed(uid: str, day: date, data: dict) -> None:
    """RestoreConflict when the day's rule, or a rule split from it (even if the rule itself is gone for
    good), already has this day: restoring the deleted copy as well would count the expense twice.

    A day moved past its rule's end by hand, with nothing else on that date, is restored as usual.
    """
    rule_ids = _rule_lineage(uid)
    if not rule_ids:
        return
    for entry in ExpenseEntry.query.filter(ExpenseEntry.recurring_id.in_(rule_ids), ExpenseEntry.date == day).all():
        if not same_record(entry, data):
            raise RestoreConflict(_('%(title)s for %(date)s is already there again (added back, or billed by the rule it was split into), so this copy cannot be restored. Delete it for good instead.',
                                    title=data.get('title') or '', date=day))


def _rule_from_trash(ref: dict) -> RecurringExpense | None:
    """Restore the deleted recurring rule ``ref`` points at, if it is in the trash; returns the restored rule."""
    for stash in UndoStash.query.filter(UndoStash.kind == 'expense_rule', UndoStash.module == 'expenses').all():
        rule_data = json.loads(stash.payload).get('rule') or {}
        if _same_rule(rule_data, ref):
            # Bringing the rule back restarts its charges, so it takes the right to restore the rule itself
            if not may_restore(stash.owner):
                raise RestoreConflict(_('Its recurring rule %(title)s is in the trash too, and only %(name)s or the admin can restore it. Ask them to restore the rule first; then this day can be restored.',
                                        title=rule_data.get('title') or ref.get('title') or '', name=stash.owner or '?'))
            restore_stash(stash)
            db.session.flush()
            return _rule_by_identity(ref)
    return None


@restorer('expense_entry')
@serialized
def _restore_expense_entry(payload: dict):
    data = payload['row']
    ref = payload.get('rule')
    if not ref:
        restore_row(ExpenseEntry, data)
        return None
    note = None
    day = date.fromisoformat(data['date'])
    if ref.get('uid'):
        _refuse_if_billed(ref['uid'], day, data)
    rule = _rule_by_identity(ref)
    if rule is None:
        # The rule was deleted after this day: bring it back from the trash as well, when it is there
        rule = _rule_from_trash(ref)
        if rule is None:
            restore_row(ExpenseEntry, data, recurring_id=None)
            return _('Its recurring rule %(title)s no longer exists, so it was restored as a one-off expense.', title=ref.get('title') or '')
        note = _('Its recurring rule %(title)s was restored too.', title=rule.title)
    if not ref.get('uid') and rule.end_date and day > rule.end_date:
        # Trashed before rules had a uid, so the rules it was split into are unknown: a newer rule may have
        # billed this day, and restoring this one too would count the expense twice
        raise RestoreConflict(_('%(title)s for %(date)s is no longer part of its recurring rule, which was changed after the day was deleted. Delete it for good, or add the day on the Expenses page if it is still needed.',
                                title=data.get('title') or '', date=day))
    twin = ExpenseEntry.query.filter_by(recurring_id=rule.id, date=day).first()
    if twin is not None and not same_record(twin, data):
        raise RestoreConflict(_('%(title)s for %(date)s was added back since it was deleted, so this copy cannot be restored. Delete it for good instead.',
                                title=data.get('title') or '', date=day))
    restore_row(ExpenseEntry, data, recurring_id=rule.id)
    return note


def _parse_split(raw) -> list:
    return list(parse_split(raw)[1])


def _split_shares(amount: float, weights: dict, precision: int = 2, payer: str = '') -> dict:
    """Each member's part of `amount`, in proportion to their weight.

    Parts are whole currency units (per `precision`) that add up to `amount` exactly,
    so settling the displayed figures never leaves a stray 0.01 behind. The payer
    absorbs the rounding difference when they share the expense.
    """
    # Each weight as a fraction of the largest first, so even huge weights (or older rows holding
    # them) never overflow; unusable weights count as nothing
    weights = {m: w for m, w in weights.items() if isinstance(w, (int, float)) and math.isfinite(w) and w > 0}
    if not weights:
        return {}
    largest = max(weights.values())
    weights = {m: w / largest for m, w in weights.items()}
    total = sum(weights.values())
    factor = 10 ** precision
    units = {m: round(amount * factor * (w / total)) for m, w in weights.items()}
    diff = round(amount * factor) - sum(units.values())
    if diff and payer in units:
        units[payer] += diff
    elif diff:
        step = 1 if diff > 0 else -1
        for m in list(units)[:abs(diff)]:
            units[m] += step
    return {m: u / factor for m, u in units.items()}


# The largest split value accepted (shares, percent or amount); far above any real split
MAX_SPLIT_WEIGHT = 1e12


def _split_people(config) -> list:
    """Everyone who can pay or share: family members plus the admin."""
    people = list(config.get('family_members') or [])
    admin = config.get('admin_name')
    if people and admin and admin not in people:
        people.append(admin)
    return people


def _all_finite(*values) -> bool:
    """False when any given number is NaN or infinite (None is allowed)."""
    return all(v is None or math.isfinite(v) for v in values)


def _amount_problem(amount, quantity=None, unit_price=None, check_amount=True) -> str | None:
    """Why these numbers cannot be saved, or None. Older rows may hold zeros; they are fixed when next saved."""
    if unit_price is not None and unit_price <= 0:
        return _('Unit price must be greater than zero.')
    if quantity is not None and quantity <= 0:
        return _('Quantity must be greater than zero.')
    if check_amount and (amount is None or amount <= 0):
        return _('Amount must be greater than zero.')
    return None


class FormError(ValueError):
    """A submitted value the user has to fix; user_message is the text to show them."""

    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


class SplitError(FormError):
    """A submitted split that breaks its mode's rules."""


def _form_number(value, default=None):
    """A number typed into a form, or `default` when the field is blank.

    Text that is not a number ("abc") comes back as NaN, so the _all_finite() check
    every caller makes turns it into "Invalid amount." instead of a server error.
    """
    if value is None or str(value).strip() == '':
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return math.nan


def _split_from_form(form, total: float | None = None):
    """Members ticked under "Split with", as stored JSON (None when not shared).

    Uneven splits must add up the way their mode says (percentages to 100, amounts
    to `total`); anything else raises SplitError rather than being reshaped silently.
    """
    members = {}
    for raw in form.getlist('split_with'):
        name = sanitize_text(raw or '').strip()
        if name and name not in members:
            members[name] = raw
    if not members:
        return None
    mode = form.get('split_mode') or 'equal'
    if mode not in ('shares', 'percent', 'amount'):
        return json.dumps(list(members))
    weights = {}
    for name, raw in members.items():
        try:
            w = float(form.get(f'split_weight__{raw}') or 0)
        except (TypeError, ValueError):
            raise SplitError(_('Invalid split value for %(name)s.', name=name))
        if not math.isfinite(w) or w < 0 or w > MAX_SPLIT_WEIGHT:
            raise SplitError(_('Invalid split value for %(name)s.', name=name))
        if w > 0:
            weights[name] = w
    if not weights:
        raise SplitError(_('Enter a split value for at least one person.'))
    entered = sum(weights.values())
    if mode == 'percent' and abs(entered - 100) > 0.01:
        raise SplitError(_('Percentages add up to %(entered)s%%, not 100%%.', entered=f'{entered:g}'))
    if mode == 'amount':
        precision = _load_expense_settings().get('fraction_precision', 2)
        if total is None or not math.isfinite(total) or abs(entered - total) > 0.5 / (10 ** precision):
            raise SplitError(_('Split amounts must add up to the expense amount.'))
    return json.dumps({'mode': mode, 'weights': weights})


def _compute_balances(precision: int = 2) -> dict:
    """All-time net balance per member and a short list of payments that settles everyone up.

    Shared expenses credit the payer and charge each member their part of the split.
    Settlements credit the payer and debit the recipient (split_with[0]).
    """
    net: dict[str, float] = {}
    rows = ExpenseEntry.query.filter(
        (ExpenseEntry.skipped.is_(None)) | (ExpenseEntry.skipped.is_(False)),
        ExpenseEntry.split_with.isnot(None),
    ).all()
    for e in rows:
        weights = parse_split(e.split_with)[1]
        members = list(weights)
        amount = float(e.amount or 0)
        payer = e.payer or ''
        if not members or not payer or amount == 0:
            continue
        net[payer] = net.get(payer, 0.0) + amount
        if e.is_settlement:
            net[members[0]] = net.get(members[0], 0.0) - amount
        else:
            for m, share in _split_shares(amount, weights, precision, payer).items():
                net[m] = net.get(m, 0.0) - share

    eps = 0.5 / (10 ** precision)
    creditors = sorted(((v, k) for k, v in net.items() if v > eps), reverse=True)
    debtors = sorted(((-v, k) for k, v in net.items() if v < -eps), reverse=True)
    creditors = [[v, k] for v, k in creditors]
    debtors = [[v, k] for v, k in debtors]
    settlements = []
    i = j = 0
    while i < len(debtors) and j < len(creditors):
        pay = min(debtors[i][0], creditors[j][0])
        settlements.append({'from': debtors[i][1], 'to': creditors[j][1], 'amount': round(pay, precision)})
        debtors[i][0] -= pay
        creditors[j][0] -= pay
        if debtors[i][0] <= eps:
            i += 1
        if creditors[j][0] <= eps:
            j += 1
    return {
        'net': {k: round(v, precision) for k, v in sorted(net.items()) if abs(v) > eps},
        'settlements': settlements,
    }


def open_balances() -> dict:
    """{name: (what they are owed, or owe when it is negative; the same as text)} for everyone who is not settled up."""
    settings = _load_expense_settings()
    net = _compute_balances(settings['fraction_precision'])['net']
    return {name: (value, money(abs(value), settings)) for name, value in net.items()}


def _missing_recurring_days(month_start: date, month_end: date, today: date) -> dict:
    """Scheduled recurring days in the month whose entry was deleted, so they can be added back."""
    missing: dict[str, list] = {}
    for r in RecurringExpense.query.all():
        lower = max(month_start, r.effective_from or r.start_date or month_start)
        upper = min(month_end, today)
        if r.last_generated_date:
            upper = min(upper, r.last_generated_date)
        if upper < lower:
            continue
        existing = {
            e.date for e in ExpenseEntry.query.filter(
                ExpenseEntry.recurring_id == r.id,
                ExpenseEntry.date >= lower,
                ExpenseEntry.date <= upper,
            ).all()
        }
        for d in _rule_occurrences(r, upper, today):
            if d >= lower and d not in existing:
                missing.setdefault(d.strftime('%Y-%m-%d'), []).append({'rule_id': r.id, 'title': r.title, 'creator': r.creator or ''})
    return missing


def _load_expense_settings() -> dict:
    settings = {'currency': '\u20b9', 'categories': [], 'added_categories': [], 'fraction_factor': 100, 'fraction_precision': 2}
    try:
        rows = db.session.execute(db.text("SELECT key, value FROM app_setting WHERE key IN ('currency','categories','added_categories','fraction_factor')"))
        data = {k: v for k, v in rows}
        if data.get('currency'):
            settings['currency'] = data['currency']
        if data.get('categories'):
            settings['categories'] = [c.strip() for c in data['categories'].split(',') if c.strip()]
        settings['added_categories'] = stored_tags(data.get('added_categories'))
        if data.get('fraction_factor'):
            try:
                settings['fraction_factor'] = max(1, int(data['fraction_factor']))
            except Exception:
                settings['fraction_factor'] = 100
    except Exception:
        # Best-effort: fall back to default settings but log for diagnostics
        current_app.logger.exception('Failed to load expense settings; using defaults')
    settings['fraction_precision'] = _fraction_factor_precision(settings.get('fraction_factor'))
    return settings


def category_choices(settings: dict) -> list:
    """The categories to offer: the ones in the settings, then the ones people added by typing them."""
    known = {name.casefold() for name in settings['categories']}
    return settings['categories'] + [name for name in settings['added_categories'] if name.casefold() not in known]


def match_category(typed, current: str | None = None) -> str | None:
    """A typed category as it is stored: the spelling that is offered already when only the capitals differ.

    ``current`` is what the record has now. Left as it was, it stays exactly that, offered or not.
    """
    name = bleach.clean(typed or '').strip()
    if not name or name == current:
        return name or None
    return next((known for known in category_choices(_load_expense_settings()) if known.casefold() == name.casefold()), name)


def remember_category(name: str | None) -> None:
    """Offer a category that was just typed for the first time from now on. Joins the caller's transaction."""
    settings = _load_expense_settings()
    if name and len(name) <= 64 and name.casefold() not in {known.casefold() for known in category_choices(settings)}:
        _store_setting('added_categories', json.dumps(settings['added_categories'] + [name]))


def _store_setting(key: str, value: str) -> None:
    db.session.execute(db.text('CREATE TABLE IF NOT EXISTS app_setting (key TEXT PRIMARY KEY, value TEXT)'))
    db.session.execute(db.text('INSERT INTO app_setting(key, value) VALUES(:k, :v) '
                               'ON CONFLICT(key) DO UPDATE SET value=excluded.value'), {'k': key, 'v': value})


# A budget turns amber from this share of it, and red once it is passed
BUDGET_WARN_AT = 0.8


def household_budgets() -> list:
    """The household's budgets, overall first. Per-person budgets (member set) are not used yet."""
    rows = ExpenseBudget.query.filter(ExpenseBudget.member.is_(None)).all()
    return sorted(rows, key=lambda b: (b.category is not None, (b.category or '').casefold()))


def budget_status(total: float, per_category: dict, precision: int = 2) -> list:
    """Each household budget with what was spent against it this month and how close it is."""
    status = []
    for b in household_budgets():
        spent = total if b.category is None else per_category.get(b.category, 0.0)
        ratio = spent / b.amount if b.amount else 0.0
        status.append({
            'category': b.category,
            'amount': round(b.amount, precision),
            'spent': round(spent, precision),
            'percent': round(ratio * 100),
            'level': 'over' if ratio > 1 else ('near' if ratio >= BUDGET_WARN_AT else 'ok'),
        })
    return status


def month_spending(month_start: date, month_end: date) -> tuple[float, dict]:
    """(total, per category) spent in the month; skipped days and settlements do not count."""
    rows = ExpenseEntry.query.filter(
        ExpenseEntry.date >= month_start, ExpenseEntry.date <= month_end,
        (ExpenseEntry.skipped.is_(None)) | (ExpenseEntry.skipped.is_(False)),
        (ExpenseEntry.is_settlement.is_(None)) | (ExpenseEntry.is_settlement.is_(False)),
    ).all()
    total, per_category = 0.0, {}
    for e in rows:
        amount = float(e.amount or 0)
        total += amount
        if e.category:
            per_category[e.category] = per_category.get(e.category, 0.0) + amount
    return total, per_category


def budgets_over(today: date) -> list:
    """Budgets already passed this month, for the note on the Home page."""
    if not ExpenseBudget.query.filter(ExpenseBudget.member.is_(None)).first():
        return []
    first = today.replace(day=1)
    last = first.replace(day=_calendar.monthrange(first.year, first.month)[1])
    total, per_category = month_spending(first, last)
    precision = _load_expense_settings().get('fraction_precision', 2)
    return [b for b in budget_status(total, per_category, precision) if b['level'] == 'over']


def _build_month_payload(y: int, m: int) -> dict:
    month_start = date(y, m, 1)
    last_day = _calendar.monthrange(y, m)[1]
    month_end = date(y, m, last_day)

    q_entries = (
        ExpenseEntry.query
        .filter(ExpenseEntry.date >= month_start, ExpenseEntry.date <= month_end)
        .order_by(ExpenseEntry.date.asc(), ExpenseEntry.timestamp.asc())
        .all()
    )
    by_date: dict[str, dict] = {}
    total = 0.0
    per_payer: dict[str, float] = {}
    per_category: dict[str, float] = {}
    # Spending without a category; shown in the chart, never counted toward a category budget
    uncategorised = 0.0
    # What each person actually bears after splits (unshared expenses stay with the payer)
    per_share: dict[str, float] = {}
    settings = _load_expense_settings()
    precision = settings.get('fraction_precision', 2)
    for e in q_entries:
        ds = e.date.strftime('%Y-%m-%d')
        by_date.setdefault(ds, {'total': 0.0, 'entries': []})
        split_mode, split_weights = parse_split(e.split_with)
        shares = {} if e.is_settlement else _split_shares(float(e.amount or 0), split_weights, precision, e.payer or '')
        # Skipped days and settlements are shown but never count as spending
        if not e.skipped and not e.is_settlement:
            amt = float(e.amount or 0)
            by_date[ds]['total'] += amt
            total += amt
            per_payer[e.payer or ''] = per_payer.get(e.payer or '', 0.0) + amt
            for name, part in (shares or {e.payer or '': amt}).items():
                per_share[name] = per_share.get(name, 0.0) + part
            if e.category:
                per_category[e.category] = per_category.get(e.category, 0.0) + amt
            else:
                uncategorised += amt
        by_date[ds]['entries'].append({
            'id': e.id,
            'title': e.title,
            'category': e.category,
            'unit_price': float(e.unit_price) if e.unit_price is not None else None,
            'amount': float(e.amount or 0),
            'quantity': float(e.quantity or 0) if e.quantity is not None else None,
            'recurring_id': e.recurring_id,
            'payer': e.payer or '',
            'skipped': bool(e.skipped),
            'split_with': list(split_weights),
            'split_mode': split_mode,
            'split_weights': split_weights,
            'shares': {name: round(part, precision) for name, part in shares.items()},
            'is_settlement': bool(e.is_settlement),
            'created_by': e.created_by or '',
            'owner': entry_owner(e),
        })

    top_category = None
    if per_category:
        top_category = max(per_category.items(), key=lambda kv: kv[1])[0]

    payload = {
        'by_date': by_date,
        'missing_recurring': _missing_recurring_days(month_start, month_end, date.today()),
        'balances': _compute_balances(precision),
        'budgets': budget_status(total, per_category, precision),
        'summary': {
            'total_this_month': total,
            'per_payer': per_payer,
            'per_share': per_share,
            'per_category': per_category,
            'uncategorised': uncategorised,
            'top_category': top_category,
        },
        'year': y,
        'month': m,
        'settings': settings,
    }
    return payload


# The parts of the address that say what the page shows, kept after a change
_FILTERS = ('q', 'cat', 'who', 'sort')
_VIEW = ('y', 'm', 'sel', *_FILTERS)


def _back(d: date | None = None, *keep: str):
    """Back to the month and day that were open; ``d`` opens that day instead."""
    if d is not None:
        return back_to('main.expenses', *_FILTERS, *keep, y=d.year, m=d.month, sel=d.isoformat())
    return back_to('main.expenses', *_VIEW, *keep)


def _back_to_rules(*keep: str, tab: str = 'recurring-rules'):
    return back_to('main.recurring_expenses_page', *keep, tab=tab)


@main_bp.route('/expenses', methods=['GET', 'POST'])
def expenses():
    # An address from before the rules had a page of their own
    if request.args.get('open') == 'recurring':
        return redirect(url_for('main.recurring_expenses_page'))
    # Ensure recurring entries are generated up to today for a consistent view
    _generate_recurring_entries_until(date.today())
    if request.method == 'POST':
        if request.form.get('form_type') == 'recurring':
            return _add_recurring_rule()
        return _save_entry(request.form.get('id', type=int))
    return _render_expenses()


def _add_recurring_rule():
    title = bleach.clean(request.form.get('title', '')).strip()
    unit_price = _form_number(request.form.get('unit_price'), 0.0)
    default_quantity = _form_number(request.form.get('default_quantity'), 1.0)
    frequency = request.form.get('frequency')
    monthly_mode = request.form.get('monthly_mode')
    start = parse_date(request.form.get('start_date')) or date.today()
    try:
        if not title:
            raise FormError(_('Give the expense a title.'))
        if not _all_finite(unit_price, default_quantity):
            raise FormError(_('Invalid amount.'))
        problem = _amount_problem(None, default_quantity, unit_price, check_amount=False)
        if problem:
            raise FormError(problem)
        split_with = _split_from_form(request.form, unit_price * default_quantity)
    except FormError as exc:
        flash(exc.user_message, 'error')
        return _back_to_rules('add')
    category = match_category(request.form.get('category'))
    remember_category(category)
    db.session.add(RecurringExpense(
        title=title, unit_price=unit_price, default_quantity=default_quantity,
        frequency=frequency if frequency in ('daily', 'weekly', 'monthly') else 'daily',
        monthly_mode=monthly_mode if monthly_mode in ('day_of_month', 'calendar') else 'day_of_month',
        category=category, start_date=start,
        end_date=parse_date(request.form.get('end_date')), creator=bleach.clean(request.form.get('creator', '')),
        effective_from=start, split_with=split_with))
    db.session.commit()
    flash(_('Recurring expense added.'), 'success')
    return _back_to_rules()


def _save_entry(entry_id: int | None = None):
    """Add an expense, or change one. A problem shows the form again with what was typed."""
    entry = db.get_or_404(ExpenseEntry, entry_id) if entry_id else None
    user = sanitize_text(request.form.get('user', ''))
    if entry is not None and not can_modify(user, entry_owner(entry)):
        flash(_('Not allowed to edit entry.'), 'error')
        return _back()

    def text(name):
        """A field as typed; when changing an entry, a field the form does not have stays as it is."""
        value = request.form.get(name)
        return bleach.clean(value).strip() if value is not None else (getattr(entry, name) if entry is not None else '') or ''

    def number(name):
        return _form_number(request.form.get(name), getattr(entry, name) if entry is not None and name not in request.form else None)

    values = {'title': text('title'), 'category': match_category(text('category'), entry.category if entry is not None else None), 'payer': text('payer'),
              'date': parse_date(request.form.get('date')) or (entry.date if entry is not None else date.today()),
              'unit_price': number('unit_price'), 'quantity': number('quantity'), 'amount': number('amount')}
    if not values['amount'] and values['unit_price'] is not None:
        # A blank quantity means one unit, not zero
        values['amount'] = values['unit_price'] * (values['quantity'] if values['quantity'] is not None else 1)
    try:
        if not values['title']:
            raise FormError(_('Give the expense a title.'))
        if not _all_finite(values['amount'], values['unit_price'], values['quantity']):
            raise FormError(_('Invalid amount.'))
        problem = _amount_problem(values['amount'], values['quantity'])
        if problem:
            raise FormError(problem)
        if entry is None or request.form.get('split_present'):
            values['split_with'] = _split_from_form(request.form, values['amount'])
    except FormError as exc:
        flash(exc.user_message, 'error')
        return _render_expenses(_typed_entry(entry, values['date']))
    if entry is None or values['category'] != entry.category:
        remember_category(values['category'])
    if entry is None:
        db.session.add(ExpenseEntry(created_by=user or None, **values))
    else:
        for name, value in values.items():
            setattr(entry, name, value)
    db.session.commit()
    flash(_('Expense added.') if entry is None else _('Expense updated.'), 'success')
    return _back(values['date'])


def _entry_form(entry: ExpenseEntry | None, day: date, payer: str = '') -> SimpleNamespace:
    """What the form starts with: an entry to change, or a new one for ``day``."""
    mode, weights = parse_split(entry.split_with) if entry is not None else ('equal', {})
    return SimpleNamespace(
        id=entry.id if entry is not None else None, owner=entry_owner(entry) if entry is not None else None,
        date=entry.date if entry is not None else day, title=entry.title if entry is not None else '',
        category=(entry.category or '') if entry is not None else '', payer=entry.payer if entry is not None else payer,
        quantity=entry.quantity if entry is not None else None, unit_price=entry.unit_price if entry is not None else None,
        amount=entry.amount if entry is not None else None, split_mode=mode, split_weights=weights)


def _typed_entry(entry: ExpenseEntry | None, day: date) -> SimpleNamespace:
    form = _entry_form(entry, day)
    typed = request.form
    form.date = day
    for name in ('title', 'category', 'payer', 'quantity', 'unit_price', 'amount'):
        if name in typed:
            setattr(form, name, sanitize_text(typed[name]))
    form.split_mode = typed.get('split_mode', 'equal')
    form.split_weights = {name: sanitize_text(typed.get(f'split_weight__{name}', '')) for name in map(sanitize_text, typed.getlist('split_with'))}
    return form


def _render_expenses(form: SimpleNamespace | None = None):
    today = date.today()
    asked = number_arg('y', today.year), number_arg('m', today.month)
    month = date(*asked, 1) if 1900 <= asked[0] <= 2200 and asked[1] <= 12 else today.replace(day=1)
    day = form.date if form else date_arg('sel')
    if day is None and month_of(today) == month:
        day = today
    if day is not None and 'y' not in request.args:
        month = month_of(day)
    payload = _build_month_payload(month.year, month.month)
    settings, summary = payload['settings'], payload['summary']
    if form is None and number_arg('edit'):
        entry = db.session.get(ExpenseEntry, number_arg('edit'))
        if entry is not None and not entry.is_settlement:
            form = _entry_form(entry, entry.date)
    if form is None and 'add' in request.args:
        form = _entry_form(None, day or today)

    config = current_app.config['HOMEHUB_CONFIG']
    people = _split_people(config)
    by_date = payload['by_date']
    # A day of another month can be open when a month is only looked at
    open_day = by_date if day is None or month_of(day) == month else _build_month_payload(day.year, day.month)['by_date']

    query = (request.args.get('q') or '').strip()
    category, payer = request.args.get('cat') or None, request.args.get('who') or None
    sort = request.args.get('sort') if request.args.get('sort') in SORTS[1:] else None
    filters = {'q': query or None, 'cat': category, 'who': payer, 'sort': sort}
    listed = [e for ds in by_date.values() for e in ds['entries'] if not e['is_settlement']]

    def address(**changes):
        """The address of this view with some of it changed."""
        now = {'y': month.year, 'm': month.month, 'sel': day, **filters}
        return url_for('main.expenses', **{k: v for k, v in {**now, **changes}.items() if v is not None})

    return render_template(
        'expenses.html',
        config=config, settings=settings, summary=summary, budgets=payload['budgets'], balances=payload['balances'],
        month=month, previous_month=month_of(month, -1), next_month=month_of(month, 1), today=today, day=day,
        weeks=month_weeks(month), weekdays=weekday_names(), by_date=by_date,
        day_entries=open_day.get(day.isoformat(), {}) if day else {},
        missing=_missing_recurring_days(day, day, today).get(day.isoformat(), []) if day else [],
        groups=entry_groups(by_date, entry_filter(query, category, payer), sort or SORTS[0]),
        filters=filters, filtering=bool(query or category or payer), listed=len(listed),
        filter_categories=sorted({e['category'] or UNCATEGORISED for e in listed} | ({category} if category else set()), key=str.casefold),
        filter_payers=sorted({e['payer'] for e in listed if e['payer']} | ({payer} if payer else set()), key=str.casefold),
        colours=category_colours(summary['per_category'], settings['categories']), selecting='select' in request.args,
        categories=category_rows(summary, settings['categories']), people_chart=people_rows(summary),
        day_chart=day_chart(by_date, month, today, payload['budgets']),
        family=people, split_people=people, form=form,
        category_choices=category_choices(settings) if form else [], address=address,
        money=lambda value: money(value, settings), short_money=lambda value: short_money(value, settings),
    )


_RULE_FIELDS = ('title', 'category', 'unit_price', 'default_quantity', 'frequency', 'monthly_mode',
                'start_date', 'end_date', 'split_with')


def _parse_rule_edit(r: RecurringExpense, form, today: date) -> dict:
    """Read a rule edit form into its strategy, effective date and new values. Raises FormError (or SplitError)."""
    def _parse_date(value, fallback):
        if value in (None, ''):
            return fallback
        try:
            return datetime.strptime(value, '%Y-%m-%d').date()
        except Exception:
            return fallback

    strategy = bleach.clean(form.get('edit_strategy', 'apply_from') or 'apply_from')
    if strategy not in {'apply_from', 'split_rule', 'rewrite_all'}:
        strategy = 'apply_from'

    new_title = bleach.clean(form.get('title', r.title))
    cat_raw = form.get('category')
    new_category = r.category
    if cat_raw is not None:
        new_category = match_category(cat_raw, r.category)
    up = form.get('unit_price')
    dq = form.get('default_quantity')
    new_unit_price = _form_number(up, r.unit_price)
    new_default_quantity = _form_number(dq, r.default_quantity)
    new_frequency = bleach.clean(form.get('frequency', r.frequency) or r.frequency)
    if new_frequency not in {'daily', 'weekly', 'monthly'}:
        new_frequency = r.frequency
    new_monthly_mode = bleach.clean(form.get('monthly_mode', getattr(r, 'monthly_mode', 'day_of_month')) or 'day_of_month')
    if new_monthly_mode not in {'day_of_month', 'calendar'}:
        new_monthly_mode = getattr(r, 'monthly_mode', 'day_of_month') or 'day_of_month'
    new_start_date = _parse_date(form.get('start_date'), r.start_date)
    # The last date is optional: emptied, the rule runs on. A form without the field leaves it as it was
    new_end_date = None if form.get('end_date') == '' else _parse_date(form.get('end_date'), r.end_date)

    if not _all_finite(new_unit_price, new_default_quantity):
        raise FormError(_('Invalid amount.'))
    problem = _amount_problem(None, new_default_quantity, new_unit_price, check_amount=False)
    if problem:
        raise FormError(problem)
    if form.get('split_present'):
        qty = new_default_quantity if new_default_quantity is not None else 1.0
        new_split_with = _split_from_form(form, (new_unit_price or 0.0) * qty)
    else:
        new_split_with = getattr(r, 'split_with', None)
    effective_from = _parse_date(form.get('effective_from'), today)
    # Effective date is meaningful only for apply/split strategies and should stay
    # inside the rule's active window.
    if strategy in {'apply_from', 'split_rule'}:
        lower_bound = new_start_date or r.start_date
        upper_bound = new_end_date
        if lower_bound and effective_from < lower_bound:
            effective_from = lower_bound
        if upper_bound and effective_from > upper_bound:
            effective_from = upper_bound

    split_fallback = False
    if strategy == 'split_rule' and r.start_date and effective_from <= r.start_date:
        # Splitting at/before the current start creates an empty old window,
        # so safely fallback to apply-from behavior on the same rule.
        split_fallback = True
        strategy = 'apply_from'
        effective_from = r.start_date
    elif strategy == 'apply_from':
        if new_start_date and effective_from < new_start_date:
            effective_from = new_start_date
        if new_end_date and effective_from > new_end_date:
            effective_from = new_end_date

    values = {
        'title': new_title,
        'category': new_category,
        'unit_price': new_unit_price,
        'default_quantity': new_default_quantity,
        'frequency': new_frequency,
        'monthly_mode': new_monthly_mode,
        'start_date': new_start_date,
        'end_date': new_end_date,
        'split_with': new_split_with,
    }
    if strategy == 'split_rule':
        _split_schedule(r, values, effective_from, today)  # refuses a split that would never bill
    return {
        'strategy': strategy,
        'split_fallback': split_fallback,
        'effective_from': effective_from,
        'values': values,
    }


def _last_occurrence_before(r: RecurringExpense, d: date, today: date) -> date | None:
    """The rule's last scheduled date before ``d``, so generation resumes on its own schedule."""
    last = None
    for occurrence in _rule_occurrences(r, d - timedelta(days=1), today):
        last = occurrence
    return last


def _rewrite_resume_date(r: RecurringExpense, target: RecurringExpense, today: date) -> date | None:
    """The date after which a full rewrite of ``r`` into ``target`` goes on adding entries.

    Usually the last one generated. A rule that was cut short has no entries after its last date, so it goes on
    from there: otherwise the days in between would stay empty once the last date is moved or removed.
    """
    ends = [end for end in (r.end_date, target.end_date) if end]
    if not r.last_generated_date or not ends or r.last_generated_date <= min(ends):
        return r.last_generated_date
    return _last_occurrence_before(target, min(ends) + timedelta(days=1), today)


def _same_number(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) < 1e-9


def _entry_differs(e: ExpenseEntry, rule: RecurringExpense, with_payer: bool = True) -> bool:
    """True when the entry is not what ``rule`` would generate for that day."""
    expected = _entry_from_rule(rule, e.date)
    if (e.title or '') != (expected.title or '') or (e.category or None) != (expected.category or None):
        return True
    if not (_same_number(e.unit_price, expected.unit_price) and _same_number(e.quantity, expected.quantity)
            and _same_number(e.amount, expected.amount)):
        return True
    if parse_split(e.split_with) != parse_split(expected.split_with):
        return True
    return with_payer and (e.payer or '') != (expected.payer or '')


def _is_hand_edited(e: ExpenseEntry, r: RecurringExpense) -> bool:
    """Entries since the rule's last edit that no longer match it were changed by hand."""
    since = r.effective_from or r.start_date
    if since and e.date < since:
        return False
    return _entry_differs(e, r)


def _preview_rule_edit(r: RecurringExpense, edit: dict, today: date) -> dict:
    """Count what saving ``edit`` would do to the entries this rule already generated."""
    values = edit['values']
    strategy = edit['strategy']
    effective_from = edit['effective_from']
    target = RecurringExpense(creator=r.creator, **values)
    entries = ExpenseEntry.query.filter(ExpenseEntry.recurring_id == r.id).order_by(ExpenseEntry.date.asc()).all()
    changed, removed, added = [], [], []
    if strategy == 'rewrite_all':
        for e in entries:
            if (target.start_date and e.date < target.start_date) or (target.end_date and e.date > target.end_date):
                removed.append(e)
            elif _entry_differs(e, target, with_payer=False):
                changed.append(e)
        if values['start_date'] == r.start_date:
            target.anchor_day = r.anchor_day
        resume_after = _rewrite_resume_date(r, target, today)
        existing_dates = {e.date for e in entries}
        added = [d for d in _rule_occurrences(target, today, today)
                 if (resume_after is None or d > resume_after) and d not in existing_dates]
    else:
        if strategy == 'split_rule':
            target.start_date, target.anchor_day = _split_schedule(r, values, effective_from, today)
        elif values['start_date'] == r.start_date:
            target.anchor_day = r.anchor_day
        scheduled = {d for d in _rule_occurrences(target, today, today) if d >= effective_from}
        existing_dates = set()
        for e in entries:
            if e.date < effective_from:
                continue
            existing_dates.add(e.date)
            if e.date not in scheduled:
                removed.append(e)
            elif _entry_differs(e, target):
                changed.append(e)
        added = sorted(scheduled - existing_dates)
    touched = changed + removed
    dates = [e.date for e in touched] + list(added)
    return {
        'strategy': strategy,
        'split_fallback': edit['split_fallback'],
        'effective_from': effective_from,
        'changed': len(changed),
        'removed': len(removed),
        'added': len(added),
        'hand_edited': sum(1 for e in touched if _is_hand_edited(e, r)),
        'past': sum(1 for d in dates if d < today),
        'first_date': min(dates) if dates else None,
        'new_start': target.start_date if strategy == 'split_rule' else None,
    }


def _preview_messages(preview: dict) -> tuple[str, list]:
    total = preview['changed'] + preview['removed'] + preview['added']
    details = []
    if not total and preview['strategy'] == 'rewrite_all':
        summary = _('No existing entries will change.')
    elif not total:
        summary = _('These changes apply from %(date)s. Entries before that date stay as they are.',
                    date=preview['effective_from'])
    else:
        summary = ngettext('This will change %(num)s entry from %(date)s.',
                           'This will change %(num)s entries from %(date)s.',
                           total, date=preview['first_date'])
        if preview['removed']:
            details.append(ngettext('%(num)s entry will be removed.', '%(num)s entries will be removed.', preview['removed']))
        if preview['added']:
            details.append(ngettext('%(num)s entry will be added.', '%(num)s entries will be added.', preview['added']))
        if preview['hand_edited']:
            details.append(ngettext('%(num)s of them was edited by hand; that edit will be lost.',
                                    '%(num)s of them were edited by hand; those edits will be lost.',
                                    preview['hand_edited']))
    if preview['strategy'] == 'split_rule':
        details.append(_('The current rule will end on %(end)s and a new rule will start on %(start)s.',
                         end=preview['effective_from'] - timedelta(days=1),
                         start=preview.get('new_start') or preview['effective_from']))
    return summary, details


def _rule_snapshot(r: RecurringExpense) -> dict:
    """The rule and every entry it generated, for undo."""
    entries = ExpenseEntry.query.filter(ExpenseEntry.recurring_id == r.id).all()
    return {'rule': row_to_dict(r), 'entries': [row_to_dict(e) for e in entries], 'new_rule_id': None}


@restorer('expense_rule')
@serialized
def _restore_rule_snapshot(payload: dict) -> None:
    rule_data = payload['rule']
    rid = rule_data['id']
    # If another rule has taken this id since the delete, its entries are not ours to remove
    current = db.session.get(RecurringExpense, rid)
    doomed = [rid] if current is None or same_record(current, rule_data) else []
    successor = db.session.get(RecurringExpense, payload['new_rule_id']) if payload.get('new_rule_id') else None
    if successor is not None and stamp(successor) == payload.get('new_rule_timestamp'):
        doomed.append(successor.id)
        db.session.delete(successor)
    if doomed:
        ExpenseEntry.query.filter(ExpenseEntry.recurring_id.in_(doomed)).delete(synchronize_session=False)
    db.session.flush()
    db.session.expire_all()
    rule = restore_row(RecurringExpense, rule_data)
    for data in payload['entries']:
        restore_row(ExpenseEntry, data, recurring_id=rule.id)
    # Entries kept as history when the rule was deleted: link back the ones that are still there,
    # as they are now. One deleted since stays deleted; one edited since keeps its edit.
    for ref in payload.get('kept') or []:
        entry = db.session.get(ExpenseEntry, ref['id'])
        if entry is not None and entry.recurring_id is None and stamp(entry) == ref.get('timestamp'):
            entry.recurring_id = rule.id


def _rule_edit_from_request(rid):
    """(rule, parsed edit, error message) shared by the edit route and its preview."""
    r = db.get_or_404(RecurringExpense, rid)
    try:
        return r, _parse_rule_edit(r, request.form, date.today()), None
    except FormError as exc:
        # Our own messages (SplitError too), written for the user
        return r, None, exc.user_message
    except ValueError:
        current_app.logger.exception('Could not read the edit for recurring expense %s', rid)
        return r, None, _('Something went wrong. Please try again.')


@main_bp.route('/expenses/recurring/edit/<int:rid>/preview', methods=['POST'])
def preview_recurring_expense_edit(rid):
    """Dry run of a rule edit: what it would do to entries that already exist. Changes nothing."""
    today = date.today()
    _generate_recurring_entries_until(today)
    r, edit, error = _rule_edit_from_request(rid)
    if not can_modify(sanitize_text(request.form.get('user', '')), r.creator or ''):
        return jsonify({'ok': False, 'error': _('Not allowed to edit rule.')}), 403
    if error:
        return jsonify({'ok': False, 'error': error}), 400
    preview = _preview_rule_edit(r, edit, today)
    summary, details = _preview_messages(preview)
    preview.update(ok=True, summary=summary, details=details)
    for key in ('effective_from', 'first_date', 'new_start'):
        preview[key] = preview[key].strftime('%Y-%m-%d') if preview[key] else None
    return jsonify(preview)


@main_bp.route('/expenses/recurring/edit/<int:rid>', methods=['POST'])
def edit_recurring_expense(rid):
    r, edit, error = _rule_edit_from_request(rid)
    if not can_modify(sanitize_text(request.form.get('user', '')), r.creator or ''):
        flash(_('Not allowed to edit rule.'), 'error')
        return _back_to_rules()
    if error:
        flash(error, 'error')
        return _back_to_rules()

    today = date.today()
    strategy = edit['strategy']
    effective_from = edit['effective_from']
    values = edit['values']
    snapshot = _rule_snapshot(r)
    if values['category'] != r.category:
        remember_category(values['category'])

    if strategy == 'rewrite_all':
        if values['start_date'] != r.start_date:
            # A new start date sets its own day of the month
            r.anchor_day = None
        r.last_generated_date = _rewrite_resume_date(r, RecurringExpense(anchor_day=r.anchor_day, **values), today)
        for name in _RULE_FIELDS:
            setattr(r, name, values[name])
        r.effective_from = r.start_date

        deleted = 0
        if r.start_date:
            deleted += ExpenseEntry.query.filter(
                ExpenseEntry.recurring_id == r.id,
                ExpenseEntry.date < r.start_date
            ).delete(synchronize_session=False)
        if r.end_date:
            deleted += ExpenseEntry.query.filter(
                ExpenseEntry.recurring_id == r.id,
                ExpenseEntry.date > r.end_date
            ).delete(synchronize_session=False)
        updated = 0
        entries = ExpenseEntry.query.filter(ExpenseEntry.recurring_id == r.id).all()
        for e in entries:
            e.title = r.title
            e.category = r.category
            e.unit_price = r.unit_price
            e.quantity = r.default_quantity
            qty = r.default_quantity if r.default_quantity is not None else 1.0
            e.amount = (r.unit_price or 0.0) * qty
            e.split_with = r.split_with
            updated += 1
        db.session.commit()
        message = ngettext('Recurring rule fully rewritten. Updated %(num)s entry, removed %(deleted)s outside rule range.',
                           'Recurring rule fully rewritten. Updated %(num)s entries, removed %(deleted)s outside rule range.',
                           updated, deleted=deleted)
        category = 'warning'
    elif strategy == 'split_rule':
        split_start = effective_from
        old_end = split_start - timedelta(days=1)
        if r.end_date and old_end > r.end_date:
            old_end = r.end_date
        r.end_date = old_end

        skipped = _skipped_dates(r.id, old_end + timedelta(days=1))
        removed_from_old = ExpenseEntry.query.filter(ExpenseEntry.recurring_id == r.id, ExpenseEntry.date > old_end).count()
        ExpenseEntry.query.filter(ExpenseEntry.recurring_id == r.id, ExpenseEntry.date > old_end).delete()

        new_rule = RecurringExpense(creator=r.creator, last_generated_date=None, effective_from=split_start, **values)
        new_rule.start_date, new_rule.anchor_day = _split_schedule(r, values, split_start, today)
        # So a day deleted before the split knows the new rule may have billed it again
        new_rule.previous_uid = r.uid
        db.session.add(new_rule)
        db.session.commit()
        snapshot['new_rule_id'] = new_rule.id
        snapshot['new_rule_timestamp'] = stamp(new_rule)
        _generate_recurring_entries_until(today)
        _reapply_skips(new_rule.id, skipped)
        message = ngettext('Rule split from %(split_start)s. Old rule preserved; removed %(num)s future old-rule entry.',
                           'Rule split from %(split_start)s. Old rule preserved; removed %(num)s future old-rule entries.',
                           removed_from_old, split_start=split_start)
        category = 'success'
    else:
        historical_kept = ExpenseEntry.query.filter(
            ExpenseEntry.recurring_id == r.id,
            ExpenseEntry.date < effective_from
        ).count()

        if values['start_date'] != r.start_date:
            # A new start date sets its own day of the month
            r.anchor_day = None
        for name in _RULE_FIELDS:
            setattr(r, name, values[name])
        r.effective_from = effective_from

        skipped = _skipped_dates(r.id, effective_from)
        ExpenseEntry.query.filter(
            ExpenseEntry.recurring_id == r.id,
            ExpenseEntry.date >= effective_from
        ).delete()
        # Resume on the rule's own schedule, so a weekly or monthly rule keeps its day
        resume_after = _last_occurrence_before(r, effective_from, today)
        r.last_generated_date = resume_after or effective_from - timedelta(days=1)
        db.session.commit()

        _generate_recurring_entries_until(today)
        _reapply_skips(r.id, skipped)
        if edit['split_fallback']:
            message = _('Split at %(split_start)s would create an empty old rule window. Applied changes from %(effective_from)s on the same rule instead.',
                        split_start=effective_from, effective_from=effective_from)
            category = 'info'
        else:
            regenerated = ExpenseEntry.query.filter(
                ExpenseEntry.recurring_id == r.id,
                ExpenseEntry.date >= effective_from
            ).count()
            message = ngettext('Rule updated from %(effective_from)s. Kept %(num)s historical entry, rebuilt %(rebuilt)s from that date.',
                               'Rule updated from %(effective_from)s. Kept %(num)s historical entries, rebuilt %(rebuilt)s from that date.',
                               historical_kept, effective_from=effective_from, rebuilt=regenerated)
            category = 'success'

    offer_undo('expense_rule', snapshot, message, category)
    return _back_to_rules()


def _preview_rule_delete(r: RecurringExpense, delete_entries: bool) -> dict:
    entries = ExpenseEntry.query.filter(ExpenseEntry.recurring_id == r.id).order_by(ExpenseEntry.date.asc()).all()
    count = len(entries)
    hand_edited = sum(1 for e in entries if _is_hand_edited(e, r)) if delete_entries else 0
    details = []
    if not count:
        summary = _('It has no generated entries.')
    elif delete_entries:
        summary = ngettext('This also deletes its %(num)s generated entry (%(first)s to %(last)s).',
                           'This also deletes its %(num)s generated entries (%(first)s to %(last)s).',
                           count, first=entries[0].date, last=entries[-1].date)
        if hand_edited:
            details.append(ngettext('%(num)s of them was edited by hand.', '%(num)s of them were edited by hand.', hand_edited))
    else:
        summary = ngettext('Its %(num)s generated entry stays as history.',
                           'Its %(num)s generated entries stay as history.', count)
    return {
        'ok': True,
        'entries': count,
        'removed': count if delete_entries else 0,
        'hand_edited': hand_edited,
        'summary': summary,
        'details': details,
    }


@main_bp.route('/expenses/recurring/delete/<int:rid>/preview', methods=['POST'])
def preview_recurring_expense_delete(rid):
    """Dry run of a rule delete: how many generated entries go with it. Changes nothing."""
    r = db.get_or_404(RecurringExpense, rid)
    user = sanitize_text(request.form.get('user', ''))
    if not can_modify(user, r.creator or ''):
        return jsonify({'ok': False, 'error': _('Not allowed to delete rule.')}), 403
    delete_entries = request.form.get('delete_entries') in ('1', 'true', 'on', 'yes')
    return jsonify(_preview_rule_delete(r, delete_entries))


@main_bp.route('/expenses/recurring/delete/<int:rid>', methods=['POST'])
def delete_recurring_expense(rid):
    r = db.get_or_404(RecurringExpense, rid)
    user = sanitize_text(request.form.get('user', ''))
    if not can_modify(user, r.creator or ''):
        flash(_('Not allowed to delete rule.'), 'error')
        return _back_to_rules()
    delete_entries = request.form.get('delete_entries') in ('1', 'true', 'on', 'yes')
    _trash_expense_rule(r, delete_entries, user)
    return _back_to_rules()


@serialized
def _trash_expense_rule(r: RecurringExpense, delete_entries: bool, user: str) -> None:
    """Move a recurring expense to the trash, with its entries or keeping them as history. Commits.

    Holds the generation lock from the snapshot to the commit, so no day generated in between is lost.
    """
    snapshot = _rule_snapshot(r)
    title, creator = r.title, r.creator
    if not delete_exactly(r):
        db.session.rollback()
        flash(_('That was already deleted.'), 'info')
        return
    if delete_entries:
        try:
            ExpenseEntry.query.filter_by(recurring_id=r.id).delete()
        except Exception:
            pass
    else:
        # Kept as plain history: left pointing at this id, they would attach themselves to
        # whichever rule SQLite gives the id to next. They stay editable, so the trash keeps only
        # which rows they are: a restore relinks the ones still there and keeps their later edits.
        snapshot['kept'] = [{'id': e['id'], 'timestamp': e.get('timestamp')} for e in snapshot['entries']]
        snapshot['entries'] = []
        ExpenseEntry.query.filter_by(recurring_id=r.id).update({ExpenseEntry.recurring_id: None})
    if delete_entries:
        message = _('Recurring rule moved to the trash with its generated entries.')
    else:
        message = _('Recurring rule moved to the trash. Its generated entries are kept as history.')
    offer_undo('expense_rule', snapshot, message, trash=trash_info('expenses', title, creator, user))



@main_bp.route('/expenses/settings', methods=['POST'])
def expenses_settings():
    user = sanitize_text(request.form.get('user', ''))
    if not is_admin(user):
        flash(_('Only admin can update settings.'), 'error')
        return _back_to_rules(tab='general-settings')
    currency = sanitize_text(request.form.get('currency', ''))
    categories = sanitize_text(request.form.get('categories', ''))
    fraction_factor_raw = sanitize_text(request.form.get('fraction_factor', '100'))
    try:
        fraction_factor = max(1, int(fraction_factor_raw or '100'))
    except Exception:
        fraction_factor = 100
    try:
        _store_setting('currency', currency)
        _store_setting('categories', categories)
        _store_setting('fraction_factor', str(fraction_factor))
        db.session.commit()
        flash(_('Settings saved.'), 'success')
    except Exception:
        flash(_('Failed to save settings.'), 'error')
    return _back_to_rules(tab='general-settings')


# --- Categories: which are offered, taking one off the list, renaming ---

def category_list(settings: dict) -> list:
    """Every category with how much uses it: [{name, key, entries, rules, origin}]. ``key`` names its row on the page.

    origin: 'settings' (the admin's list), 'added' (typed by somebody) or None (only still on expenses).
    """
    def used(model, *where):
        return dict(db.session.query(model.category, db.func.count(model.id))
                    .filter(model.category.isnot(None), model.category != '', *where).group_by(model.category))
    entries, rules = used(ExpenseEntry), used(RecurringExpense)
    origin = {name: 'added' for name in category_choices(settings)}
    origin.update((name, 'settings') for name in settings['categories'])
    others = sorted({*entries, *rules} - set(origin), key=str.casefold)
    return [{'name': name, 'key': hashlib.sha256(name.encode()).hexdigest()[:12], 'entries': entries.get(name, 0), 'rules': rules.get(name, 0), 'origin': origin.get(name)}
            for name in [*origin, *others]]


def _store_categories(settings: dict, categories: list, added: list) -> dict:
    """Store both lists; returns them as they were and as they are now, for undo."""
    _store_setting('categories', ','.join(categories))
    _store_setting('added_categories', json.dumps(added))
    return {'before': {name: settings[name] for name in ('categories', 'added_categories')},
            'after': {'categories': categories, 'added_categories': added}}


def _take_back(now: list, before: list, after: list) -> list:
    """The list as it is now without what one change did to it. What others added since stays."""
    names = [name for name in now if name not in after or name in before]
    for i, name in enumerate(before):
        if name not in after and name not in names:
            # Behind the nearest name that stood in front of it
            names.insert(next((names.index(other) + 1 for other in reversed(before[:i]) if other in names), 0), name)
    return names


def _set_category(model, ids: list, old: str, new: str) -> None:
    """Change the category of these records, but only where it is still ``old``."""
    for i in range(0, len(ids), 500):
        model.query.filter(model.id.in_(ids[i:i + 500]), model.category == old).update(
            {model.category: new}, synchronize_session=False)


@restorer('expense_categories')
def _restore_categories(payload: dict) -> None:
    before, after, now = payload['before'], payload['after'], _load_expense_settings()
    categories, added = (_take_back(now[key], before[key], after[key]) for key in ('categories', 'added_categories'))
    change = payload.get('renamed')
    if change:
        old, new = change['from'], change['to']
        _set_category(ExpenseEntry, change['entries'], new, old)
        _set_category(RecurringExpense, change['rules'], new, old)
        if not change['merge'] and new not in categories + added and any(
                db.session.query(model.id).filter(model.category == new).first() for model in (ExpenseEntry, RecurringExpense)):
            # Somebody chose the new name since, so it stays on offer
            added.append(new)
        if change['budget'] is not None and not ExpenseBudget.query.filter_by(member=None, category=old).first():
            budget = ExpenseBudget.query.filter_by(member=None, category=new).first()
            if change['merged_budget']:
                db.session.add(ExpenseBudget(category=old, member=None, **change['budget']))
            elif budget is not None:
                budget.category = old
    _store_setting('categories', ','.join(categories))
    _store_setting('added_categories', json.dumps([name for name in added if name not in categories]))


def _rename_from_request() -> dict:
    """What renaming a category would change. Raises FormError; writes nothing."""
    settings = _load_expense_settings()
    known = {c['name']: c for c in category_list(settings)}
    old = request.form.get('from') or ''
    new = sanitize_text(request.form.get('to'))
    if old not in known:
        raise FormError(_('That category is no longer there.'))
    if not new:
        raise FormError(_('Give the category a name.'))
    if ',' in new or len(new) > 64:
        raise FormError(_('A category name has at most 64 characters and no comma.'))
    if new not in known:
        # The same name with other capitals is the same category, unless it is the one being renamed
        new = next((name for name in known if name != old and name.casefold() == new.casefold()), new)
    if new == old:
        raise FormError(_('That is already its name.'))
    budgets = {b.category: b for b in household_budgets()}
    return {'settings': settings, 'from': old, 'to': new, 'merge': new in known, 'entries': known[old]['entries'],
            'rules': known[old]['rules'], 'budget': budgets.get(old), 'merged_budget': old in budgets and new in budgets}


@main_bp.route('/expenses/categories/rename/preview', methods=['POST'])
def preview_category_rename():
    """Says what a rename would change, for the question before it. Changes nothing."""
    if not is_admin(sanitize_text(request.form.get('user', ''))):
        return jsonify({'ok': False, 'error': _('Only admin can update settings.')}), 403
    try:
        change = _rename_from_request()
    except FormError as exc:
        return jsonify({'ok': False, 'error': exc.user_message}), 400
    names = {'old': plain(change['from']), 'new': plain(change['to'])}
    details = []
    if change['rules']:
        details.append(ngettext('%(num)s recurring expense changes too.', '%(num)s recurring expenses change too.', change['rules']))
    if change['merged_budget']:
        details.append(_('Both have a budget. The one of "%(new)s" stays, the one of "%(old)s" is removed.', **names))
    elif change['budget'] is not None:
        details.append(_('Its budget moves along.'))
    return jsonify({
        'ok': True, 'details': details,
        'title': _('Merge "%(old)s" into "%(new)s"?', **names) if change['merge'] else _('Rename "%(old)s" to "%(new)s"?', **names),
        'summary': ngettext('%(num)s expense changes to "%(new)s", past ones included.',
                            '%(num)s expenses change to "%(new)s", past ones included.', change['entries'], new=names['new']),
        'confirm': _('Merge') if change['merge'] else _('Rename'),
    })


@main_bp.route('/expenses/categories/rename', methods=['POST'])
def rename_category():
    """Rename a category everywhere, or merge it into another one. Can be undone."""
    if not is_admin(sanitize_text(request.form.get('user', ''))):
        flash(_('Only admin can update settings.'), 'error')
        return _back_to_rules(tab='general-settings')
    try:
        change = _rename_from_request()
    except FormError as exc:
        flash(exc.user_message, 'error')
        return _back_to_rules('rename', tab='general-settings')
    settings, old, new, budget = change['settings'], change['from'], change['to'], change['budget']
    ids = {model: [row[0] for row in db.session.query(model.id).filter(model.category == old)]
           for model in (ExpenseEntry, RecurringExpense)}

    def renamed(names):
        """The list with the new name in the place of the old one, once."""
        return list(dict.fromkeys(new if name == old else name for name in names))
    listed = renamed(settings['categories'])
    snapshot = _store_categories(settings, listed, [name for name in renamed(settings['added_categories']) if name not in listed])
    snapshot['renamed'] = {'from': old, 'to': new, 'merge': change['merge'], 'entries': ids[ExpenseEntry], 'rules': ids[RecurringExpense],
                           'budget': {'amount': budget.amount, 'updated_by': budget.updated_by} if budget is not None else None,
                           'merged_budget': change['merged_budget']}
    for model, chosen in ids.items():
        _set_category(model, chosen, old, new)
    if budget is not None:
        if change['merged_budget']:
            db.session.delete(budget)
        else:
            budget.category = new
    names = {'old': plain(old), 'new': plain(new)}
    offer_undo('expense_categories', snapshot, _('"%(old)s" is now part of "%(new)s".', **names) if change['merge']
               else _('"%(old)s" is now called "%(new)s".', **names))
    return _back_to_rules(tab='general-settings')


@main_bp.route('/expenses/categories/remove', methods=['POST'])
def remove_category():
    """Stop offering a category somebody typed. Its expenses keep it. Can be undone."""
    back = _back_to_rules(tab='general-settings')
    if not is_admin(sanitize_text(request.form.get('user', ''))):
        flash(_('Only admin can update settings.'), 'error')
        return back
    settings, name = _load_expense_settings(), request.form.get('name') or ''
    if name not in settings['added_categories']:
        flash(_('Only a category that was added by typing it can be removed here.'), 'error')
        return back
    snapshot = _store_categories(settings, settings['categories'], [other for other in settings['added_categories'] if other != name])
    offer_undo('expense_categories', snapshot, _('"%(name)s" is no longer offered. Its expenses keep it.', name=plain(name)))
    return back


@main_bp.route('/expenses/budgets', methods=['POST'])
def expenses_budgets():
    """Save the household's monthly budgets: an overall one and one per category, all optional."""
    user = sanitize_text(request.form.get('user', ''))
    back = _back_to_rules(tab='general-settings')
    if not is_admin(user):
        flash(_('Only admin can update settings.'), 'error')
        return back
    budgets = {}
    for raw_category, raw_amount in zip(request.form.getlist('budget_category'), request.form.getlist('budget_amount')):
        category = sanitize_text(raw_category or '').strip()[:64] or None
        amount = _form_number(raw_amount)
        if amount is None or amount == 0:
            continue
        if not math.isfinite(amount) or amount < 0:
            flash(_('Invalid budget for %(name)s.', name=category or _('Overall')), 'error')
            return back
        budgets[category] = amount
    ExpenseBudget.query.filter(ExpenseBudget.member.is_(None)).delete(synchronize_session=False)
    for category, amount in budgets.items():
        db.session.add(ExpenseBudget(category=category, member=None, amount=amount, updated_by=user))
    db.session.commit()
    flash(_('Budgets saved.'), 'success')
    return back


@main_bp.route('/expenses/delete/<int:entry_id>', methods=['POST'])
def delete_expense_entry(entry_id):
    entry = db.get_or_404(ExpenseEntry, entry_id)
    user = sanitize_text(request.form.get('user', ''))
    if not can_modify(user, entry_owner(entry)):
        flash(_('Not allowed to delete entry.'), 'error')
        return _back()
    trash_expense_entry(entry, user, _('%(title)s moved to the trash.', title=plain(entry.title)))
    return _back()


@main_bp.route('/expenses/edit/<int:entry_id>', methods=['POST'])
def edit_expense_entry(entry_id):
    return _save_entry(entry_id)


def can_skip(e: ExpenseEntry) -> bool:
    """Only a recurring day can be skipped (never a settlement); a skipped day can always be restored."""
    return e.recurring_id is not None and not e.is_settlement


@main_bp.route('/expenses/skip/<int:entry_id>', methods=['POST'])
def toggle_skip_expense_entry(entry_id):
    """Skip a day (e.g. no newspaper) without deleting it, or restore a skipped day."""
    entry = db.get_or_404(ExpenseEntry, entry_id)
    user = sanitize_text(request.form.get('user', ''))
    if not can_modify(user, entry_owner(entry)):
        flash(_('Not allowed to change entry.'), 'error')
        return _back()
    # Only recurring days can be skipped; a skipped day can always be restored
    if not entry.skipped and not can_skip(entry):
        flash(_('Only recurring days can be skipped.'), 'error')
        return _back()
    entry.skipped = not bool(entry.skipped)
    db.session.commit()
    flash(_('Day skipped.') if entry.skipped else _('Day restored.'), 'success')
    return _back()


@main_bp.route('/expenses/recurring/<int:rid>/restore', methods=['POST'])
def restore_recurring_day(rid):
    """Add back a scheduled recurring day whose entry was deleted earlier."""
    r = db.get_or_404(RecurringExpense, rid)
    user = sanitize_text(request.form.get('user', ''))
    try:
        d = datetime.strptime(request.form.get('date', ''), '%Y-%m-%d').date()
    except Exception:
        flash(_('Invalid date.'), 'error')
        return _back()
    if not can_modify(user, r.creator or ''):
        flash(_('Not allowed to restore this day.'), 'error')
        return _back()
    # Days before the rule's last apply-from edit followed settings that are no longer stored
    earliest = r.effective_from or r.start_date
    if d > date.today() or (earliest and d < earliest) or not _rule_occurs_on(r, d):
        flash(_('That day is not part of this recurring rule.'), 'error')
        return _back()
    if ExpenseEntry.query.filter_by(recurring_id=r.id, date=d).first():
        flash(_('That day is already there.'), 'info')
        return _back()
    db.session.add(_entry_from_rule(r, d))
    db.session.commit()
    flash(_('%(title)s added back for %(date)s.', title=plain(r.title), date=day_name(d)), 'success')
    return _back()


@main_bp.route('/expenses/settle', methods=['POST'])
def settle_up():
    """Record that one member paid another back."""
    user = sanitize_text(request.form.get('user', ''))
    from_member = sanitize_text(request.form.get('from_member', '')).strip()
    to_member = sanitize_text(request.form.get('to_member', '')).strip()
    try:
        amount = float(request.form.get('amount') or 0)
    except (TypeError, ValueError):
        amount = 0
    if not from_member or not to_member or from_member == to_member or not math.isfinite(amount) or amount <= 0:
        flash(_('Invalid settlement.'), 'error')
        return _back()
    if not (can_modify(user, from_member) or can_modify(user, to_member)):
        flash(_('Only the people involved can record a settlement.'), 'error')
        return _back()
    today = date.today()
    db.session.add(ExpenseEntry(
        date=today,
        title=f'Settlement: {from_member} → {to_member}',
        amount=amount,
        payer=from_member,
        split_with=json.dumps([to_member]),
        is_settlement=True,
        created_by=user or None,
    ))
    db.session.commit()
    flash(_('Settlement recorded.'), 'success')
    return _back()


@main_bp.route('/expenses/bulk-delete', methods=['POST'])
def bulk_delete_expenses():
    user = sanitize_text(request.form.get('user', ''))
    ids = request.form.getlist('ids')
    if not ids:
        flash(_('No entries selected.'), 'warning')
        return _back('select')
    stashed = []
    # Every entry and its Undo are committed together, after all ids are checked
    for entry_id in valid_ids(part for value in ids for part in value.split(',')):
        entry = db.session.get(ExpenseEntry, entry_id)
        if entry and can_modify(user, entry_owner(entry)):
            token = trash_expense_entry(entry, user, commit=False)
            if token:
                stashed.append(token)
    offer_batch_undo(stashed, ngettext('%(num)s expense moved to the trash.', '%(num)s expenses moved to the trash.', len(stashed)))
    return _back()


@main_bp.route('/api/expenses/month', methods=['GET'])
def api_expenses_month():
    # Keep recurring data up-to-date before answering
    _generate_recurring_entries_until(date.today())
    today = date.today()
    # Parse query params with clear validation and logging
    y, m = today.year, today.month
    year_q = request.args.get('year')
    month_q = request.args.get('month')
    try:
        if year_q is not None:
            y = int(year_q)
        if month_q is not None:
            m = int(month_q)
    except (ValueError, TypeError):
        current_app.logger.warning('Invalid year/month query params', extra={'year': year_q, 'month': month_q})
        # Keep defaults y, m
    # Validate month range; return helpful 400 if invalid
    if m < 1 or m > 12:
        return jsonify({
            'error': _('Invalid month parameter. Must be an integer between 1 and 12.'),
            'year': year_q if year_q is not None else y,
            'month': month_q if month_q is not None else m,
        }), 400
    payload = _build_month_payload(y, m)
    return jsonify(payload)


_CSV_COLUMNS = ('date', 'title', 'category', 'unit_price', 'quantity', 'amount', 'payer', 'split', 'recurring', 'settlement', 'added_by')
# A spreadsheet treats text starting with one of these as a formula
_CSV_FORMULA_PREFIXES = ('=', '+', '-', '@', '\t', '\r')


def _csv_text(value) -> str:
    text = '' if value is None else str(value)
    return "'" + text if text.startswith(_CSV_FORMULA_PREFIXES) else text


def _csv_number(value, precision: int | None = None) -> str:
    """A plain decimal for the CSV, never 1e+06: spreadsheets and our own import read it back as written."""
    if value is None:
        return ''
    value = float(value)
    if precision is not None:
        return f'{value:.{precision}f}'
    return plain_number(value)


def _csv_split(e: ExpenseEntry) -> str:
    """Who shares the expense, e.g. "Alice;Bob" for an even split or "Alice (60%);Bob (40%)"."""
    mode, weights = parse_split(e.split_with)
    if mode == 'equal' or e.is_settlement:
        return ';'.join(weights)
    suffix = '%' if mode == 'percent' else ''
    # Weights written out in full (123456.78, not 123457 or 1e+06), so importing them back changes nothing
    return ';'.join(f'{name} ({_csv_number(w)}{suffix})' for name, w in weights.items())


def _export_range(args, today: date):
    """(start, end, filename part) from ?month=YYYY-MM or ?start=&end=; raises FormError on bad input."""
    month_s = (args.get('month') or '').strip()
    start_s = (args.get('start') or '').strip()
    end_s = (args.get('end') or '').strip()
    if month_s and (start_s or end_s):
        raise FormError(_('Choose either a month or a start and end date, not both.'))
    if start_s or end_s:
        try:
            start = datetime.strptime(start_s, '%Y-%m-%d').date()
            end = datetime.strptime(end_s, '%Y-%m-%d').date()
        except ValueError:
            raise FormError(_('Invalid date range. Use start and end dates like 2026-10-01.'))
        if end < start:
            raise FormError(_('The end date is before the start date.'))
        return start, end, f'{start:%Y-%m-%d}-to-{end:%Y-%m-%d}'
    if month_s:
        try:
            first = datetime.strptime(month_s, '%Y-%m').date()
        except ValueError:
            raise FormError(_('Invalid month. Use a month like 2026-10.'))
    else:
        first = today.replace(day=1)
    last = first.replace(day=_calendar.monthrange(first.year, first.month)[1])
    return first, last, f'{first:%Y-%m}'


@main_bp.route('/expenses/export.csv', methods=['GET'])
def export_expenses_csv():
    """Entries for a month (?month=YYYY-MM) or a date range (?start=&end=) as a CSV file. Skipped days are left out."""
    today = date.today()
    try:
        start, end, label = _export_range(request.args, today)
    except FormError as exc:
        return Response(exc.user_message, status=400, mimetype='text/plain')
    _generate_recurring_entries_until(today)
    precision = _load_expense_settings().get('fraction_precision', 2)
    entries = (
        ExpenseEntry.query
        .filter(ExpenseEntry.date >= start, ExpenseEntry.date <= end)
        .filter((ExpenseEntry.skipped.is_(None)) | (ExpenseEntry.skipped.is_(False)))
        .order_by(ExpenseEntry.date.asc(), ExpenseEntry.timestamp.asc())
        .all()
    )
    out = io.StringIO()
    # The BOM lets Excel see the file is UTF-8, so names in Hindi and other scripts show correctly
    out.write('﻿')
    writer = csv.writer(out)
    writer.writerow(_CSV_COLUMNS)
    for e in entries:
        writer.writerow([
            e.date.strftime('%Y-%m-%d'),
            _csv_text(e.title),
            _csv_text(e.category),
            _csv_number(e.unit_price, precision),
            _csv_number(e.quantity),
            _csv_number(e.amount, precision),
            _csv_text(e.payer),
            _csv_text(_csv_split(e)),
            'yes' if e.recurring_id else 'no',
            'yes' if e.is_settlement else 'no',
            _csv_text(e.created_by),
        ])
    response = Response(out.getvalue().encode('utf-8'), mimetype='text/csv')
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    response.headers['Content-Disposition'] = f'attachment; filename="homehub-expenses-{label}.csv"'
    return response


@main_bp.route('/expenses/recurring', methods=['GET'])
def recurring_expenses_page():
    """The recurring expenses, and on a second tab the money settings and budgets."""
    today = date.today()
    _generate_recurring_entries_until(today)
    settings = _load_expense_settings()
    choices = category_choices(settings)
    config = current_app.config['HOMEHUB_CONFIG']
    budgets = {b.category or '': b.amount for b in household_budgets()}
    editing = number_arg('edit')
    tab = 'general-settings' if request.args.get('tab') == 'general-settings' else 'recurring-rules'
    return render_template(
        'expenses_recurring.html',
        rules=RecurringExpense.query.order_by(RecurringExpense.timestamp.desc()).all(),
        config=config, split_people=_split_people(config), settings=settings, budgets=budgets,
        categories=choices, category_list=category_list(settings) if tab == 'general-settings' else [], renaming=request.args.get('rename'),
        # A category that is no longer offered keeps its budget until it is emptied here
        budget_categories=choices + [name for name in budgets if name and name not in choices],
        tab=tab,
        editing=editing, adding='add' in request.args, today=today, effective_from=_default_effective_date,
        money=lambda value: money(value, settings),
    )


def _default_effective_date(r: RecurringExpense, today: date) -> date:
    """Today, kept inside the rule's own start and end."""
    day = max(today, r.start_date) if r.start_date else today
    return min(day, r.end_date) if r.end_date else day

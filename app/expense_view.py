"""What the Expenses page shows, worked out from a month's payload (_build_month_payload in blueprints/expenses.py)."""
import calendar
from collections import Counter
from datetime import date, timedelta

from flask_babel import gettext as _

from .pages import plain

# Rows past this fold into "Other", so a long category list stays readable
MAX_CATEGORY_ROWS = 8
COLOUR_SLOTS = 8


def grouped(value, currency: str, precision: int = 2) -> str:
    """A number with commas: 7,020 or 1,234.50. Rupees are grouped the Indian way (1,23,456). Whole amounts have no
    decimals."""
    value = round(float(value or 0), precision)
    whole, _dot, decimals = f'{abs(value):.{0 if value == int(value) else precision}f}'.partition('.')
    size = 2 if currency == '₹' else 3
    head, tail = whole[:-3], whole[-3:]
    parts = []
    while head:
        head, part = head[:-size], head[-size:]
        parts.insert(0, part)
    return ('-' if value < 0 else '') + ','.join([*parts, tail]) + (f'.{decimals}' if decimals else '')


def money(value, settings: dict) -> str:
    currency = settings.get('currency') or '₹'
    text = grouped(value, currency, settings.get('fraction_precision', 2))
    return f'-{currency}{text[1:]}' if text.startswith('-') else currency + text


def short_money(value, settings: dict) -> str:
    """An amount for a narrow calendar day: ₹850, ₹3.3k, ₹1.2L."""
    currency = settings.get('currency') or '₹'
    size = abs(value)
    units = [(1e7, 'Cr', 9.995e6), (1e5, 'L', 99_950)] if currency == '₹' else [(1e6, 'M', 999_950)]
    for unit, suffix, start in units + [(1e3, 'k', 1000)]:
        if size >= start:
            return f"{currency}{f'{value / unit:.1f}'.removesuffix('.0')}{suffix}"
    return f'{currency}{value:.0f}'


# "Nothing chosen" for the category filter; no category is stored as this
UNCATEGORISED = '-'
SORTS = ('name', 'date', 'amount')
# What an entry is called in the list
LABELS = ('title', 'category', 'payer')


def entry_filter(query: str, category: str | None, payer: str | None):
    """A test for the entries to list: words in the title or the category, one category, one payer."""
    words = query.casefold().split()

    def wanted(e: dict) -> bool:
        if category and (e['category'] or UNCATEGORISED) != category:
            return False
        if payer and e['payer'] != payer:
            return False
        text = f"{plain(e['title'])} {plain(e['category'])}".casefold()
        return all(word in text for word in words)
    return wanted


def entry_groups(by_date: dict, wanted=None, sort: str = 'name') -> list:
    """The month's entries, with the days of a recurring expense put together into runs of equal days.

    [{id, title, category, payer, rule, total, counted, skipped, latest, runs: [{title, category, payer, first, last,
    entries, amount, skipped}]}]. A day that was edited on its own is a run of its own; the group goes by what most
    of its days say. An expense that does not repeat is a group of its own. Settlements are left out: they are
    money paid back, not spending.

    ``sort``: recurring ones first and then by name, the latest first, or the highest total first.
    """
    groups = {}
    for day in sorted(by_date):
        for e in by_date[day]['entries']:
            if e['is_settlement'] or (wanted and not wanted(e)):
                continue
            key = ('rule', e['recurring_id']) if e['recurring_id'] is not None else ('own', e['id'])
            group = groups.setdefault(key, {'id': f"rule-{e['recurring_id']}" if e['recurring_id'] is not None else f"own-{e['id']}",
                                            'rule': e['recurring_id'], 'total': 0.0, 'counted': 0, 'skipped': 0, 'runs': []})
            on = date.fromisoformat(day)
            shown = {name: e[name] for name in LABELS}
            same = (*shown.values(), e['quantity'], e['unit_price'], e['skipped'], e['owner'])
            run = group['runs'][-1] if group['runs'] else None
            if run is None or run['same'] != same or run['last'] + timedelta(days=1) != on:
                run = {**shown, 'same': same, 'first': on, 'last': on, 'entries': [], 'amount': 0.0,
                       'skipped': e['skipped'], 'quantity': e['quantity'], 'unit_price': e['unit_price'], 'owner': e['owner']}
                group['runs'].append(run)
            run['last'] = on
            run['entries'].append(e['id'])
            run['amount'] += e['amount']
            group['latest'] = on
            if e['skipped']:
                group['skipped'] += 1
            else:
                group['total'] += e['amount']
                group['counted'] += 1
    for group in groups.values():
        days = Counter()
        for run in group['runs']:
            days[tuple(run[name] for name in LABELS)] += len(run['entries'])
        group.update(zip(LABELS, days.most_common(1)[0][0]))
    order = {'date': lambda g: (-g['latest'].toordinal(), g['title'].casefold()),
             'amount': lambda g: (-g['total'], g['title'].casefold())}
    return sorted(groups.values(), key=order.get(sort, lambda g: (g['rule'] is None, g['title'].casefold())))


def category_colours(names, ordered: list) -> dict:
    """The colour of each category in one month. A configured category always has the slot of its place in the
    settings; any other starts from its spelling and moves on when that slot is taken."""
    slots = {name: ordered.index(name) % COLOUR_SLOTS for name in names if name in ordered}
    used = set(slots.values())
    for name in sorted(set(names) - set(slots)):
        slot = sum(ord(ch) * (i + 1) for i, ch in enumerate(name)) % COLOUR_SLOTS
        for _try in range(COLOUR_SLOTS):
            if slot not in used:
                break
            slot = (slot + 1) % COLOUR_SLOTS
        slots[name] = slot
        used.add(slot)
    return {name: f'var(--chart-{slot + 1})' for name, slot in slots.items()}


def category_rows(summary: dict, categories: list) -> list:
    """[(name, amount, width in %, colour)], the largest first; the smallest are folded into "Other"."""
    colours = category_colours(summary['per_category'], categories)
    rows = [(name, value, colours[name]) for name, value in summary['per_category'].items() if value > 0]
    if summary['uncategorised'] > 0:
        rows.append((_('Uncategorised'), summary['uncategorised'], 'var(--chart-other)'))
    rows.sort(key=lambda row: -row[1])
    if len(rows) > MAX_CATEGORY_ROWS:
        rest = sum(row[1] for row in rows[MAX_CATEGORY_ROWS - 1:])
        rows = rows[:MAX_CATEGORY_ROWS - 1] + [(_('Other'), rest, 'var(--chart-other)')]
    most = max((row[1] for row in rows), default=0)
    return [(name, value, _width(value, most), colour) for name, value, colour in rows]


def people_rows(summary: dict) -> list:
    """[(name, paid, width, share, width)] of everybody who paid or shares something this month."""
    paid, share = summary['per_payer'], summary['per_share']
    names = sorted({name for name in [*paid, *share] if name}, key=lambda n: (-max(paid.get(n, 0), share.get(n, 0)), n))
    rows = [(name, paid.get(name, 0), share.get(name, 0)) for name in names if paid.get(name, 0) > 0 or share.get(name, 0) > 0]
    most = max((max(row[1:]) for row in rows), default=0)
    return [(name, p, _width(p, most), s, _width(s, most)) for name, p, s in rows]


def _width(value: float, most: float) -> float:
    return round(max(1, value / most * 100), 2) if value > 0 and most else 0


def day_chart(by_date: dict, first: date, today: date, budgets: list) -> dict | None:
    """The spending of each day as heights from 0 to 1, or None for a month without spending."""
    days = [first + timedelta(days=i) for i in range(calendar.monthrange(first.year, first.month)[1])]
    values = [by_date.get(day.isoformat(), {}).get('total', 0.0) for day in days]
    most = max(values)
    if most <= 0:
        return None
    overall = next((b['amount'] for b in budgets if b['category'] is None), None)
    daily = overall / len(days) if overall else None
    top = max(most, daily or 0)
    ticks = [n for n in (1, 5, 10, 15, 20, 25) if len(days) - n >= 3] + [len(days)]
    return {
        'days': [{'date': day, 'value': value, 'height': value / top, 'today': day == today,
                  'strong': day == today or value == most} for day, value in zip(days, values)],
        'most': most, 'daily_budget': daily, 'budget_height': daily / top if daily else None, 'ticks': ticks,
    }

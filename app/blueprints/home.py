"""The Home page: what is coming up, quick add, the notice, who is home, and the small calendar."""
import json
from datetime import date

from flask import current_app, flash, render_template, request
from flask_babel import gettext as _

from ..admin import is_admin
from ..agenda import (UP_NEXT_ROWS, UP_NEXT_TALL_ROWS, by_day, chores_between, day_groups, reminders_between, repeating_reminders_between,
                      up_next)
from ..blueprints import main_bp
from ..clock import utcnow
from ..models import Chore, ExpenseEntry, ExpiryItem, HomeStatus, MemberStatus, Note, Notice, ShoppingItem, db
from ..pages import (back_to, date_arg, feature_on, form_tags, month_of, month_weeks, parse_date, tag_summary,
                     weekday_names)
from ..security import sanitize_html, sanitize_text
from ..undo import RestoreConflict, offer_undo, restorer, row_to_dict, row_values
from .dashboard import _parse_time_param, reminder_categories, save_one_off_reminder
from .expenses import (_all_finite, _amount_problem, _form_number, _generate_recurring_entries_until,
                       _load_expense_settings, budgets_over, category_choices,
                       match_category, remember_category)
from .shopping import add_shopping_item

# What the address keeps after a change: whose things are shown, all of them, the month, and the "Add" form
# that is open. Saving that form closes it.
HOME_LISTS = ('mine', 'all', 'month')
HOME_VIEW = (*HOME_LISTS, 'add')


def who_statuses_for(family) -> dict:
    """{name: 'Home' | 'Away' | ...} for family members who have a Who is home status."""
    return {s.name: s.status for s in HomeStatus.query.all() if s.name in family}


def member_statuses_for(family) -> dict:
    """{name: text} for family members with a non-empty personal status."""
    return {ms.name: ms.text for ms in MemberStatus.query.all() if ms.name in family and (ms.text or '').strip()}


def set_home_status(name: str, status: str) -> None:
    """Store ``name``'s Who is home status (English keys such as 'Home' and 'Away') and commit."""
    hs = HomeStatus.query.filter_by(name=name).first()
    if hs:
        hs.status = status
    else:
        db.session.add(HomeStatus(name=name, status=status))
    db.session.commit()


def save_member_status(name: str, text: str) -> None:
    """Store ``name``'s personal status text and commit."""
    ms = MemberStatus.query.filter_by(name=name).first()
    now = utcnow()
    if ms:
        ms.text = text
        ms.updated_at = now
    else:
        db.session.add(MemberStatus(name=name, text=text, updated_at=now))
    db.session.commit()


def clear_member_status(name: str) -> bool:
    """Remove ``name``'s personal status; True when there was one."""
    ms = MemberStatus.query.filter_by(name=name).first()
    if not ms:
        return False
    db.session.delete(ms)
    db.session.commit()
    return True


@main_bp.route('/')
def index():
    config = current_app.config['HOMEHUB_CONFIG']
    today = date.today()
    family = list(dict.fromkeys(config.get('family_members') or []))
    budget_alerts, money = _budget_alerts(today)

    mine = sanitize_text(request.args.get('mine'))
    events = up_next(today, mine or None)
    groups = day_groups(events, today)
    # What is overdue is always shown; the rest is kept short until "Show all"
    show_all = 'all' in request.args
    overdue = sum(len(rows) for key, _day, rows in groups if key == 'overdue')
    # How many are shown: on most screens, and on a big one that is taller
    steps = [overdue + max(rows - overdue, 3) for rows in (UP_NEXT_ROWS, *UP_NEXT_TALL_ROWS)]
    if not show_all:
        left = steps[-1]
        for i, (key, day, rows) in enumerate(groups):
            groups[i] = (key, day, rows[:left])
            left = max(0, left - len(rows))
        groups = [group for group in groups if group[2]]

    month = month_of(date_arg('month') or today)
    weeks = month_weeks(month)
    window = weeks[0][0], weeks[-1][-1]
    dated = by_day(reminders_between(*window) + repeating_reminders_between(*window) + chores_between(*window), *window)

    kinds = quick_add_kinds()
    adding = request.args.get('add')
    notice = _notice()
    return render_template(
        'home.html',
        config=config,
        today=today,
        groups=groups,
        steps=steps,
        total=len(events),
        mine=mine,
        show_all=show_all,
        budget_alerts=budget_alerts,
        money=money,
        notice=notice if notice and (notice.content or '').strip() else None,
        month=month,
        previous_month=month_of(month, -1),
        next_month=month_of(month, 1),
        weeks=weeks,
        weekdays=weekday_names('narrow'),
        kinds_on={day: list(dict.fromkeys(e.kind for e in rows)) for day, rows in dated.items()},
        family=family,
        who_statuses=who_statuses_for(family),
        member_statuses=member_statuses_for(family),
        kinds=kinds,
        adding=adding if adding in {key for key, _icon, _label in kinds} | {'notice'} else None,
        **_quick_add_choices(adding, money),
    )


def _budget_alerts(today: date) -> tuple:
    """(the budgets that are over this month, the money settings to show them with)."""
    if not feature_on('expense_tracker'):
        return [], {}
    try:
        # Recurring days are added first, so the figures match the expenses page
        _generate_recurring_entries_until(today)
        return budgets_over(today), _load_expense_settings()
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Could not check budgets for the Home page')
        return [], {}


# Quick add

def quick_add_kinds() -> list:
    """What "Add" on the Home page offers: (kind, icon, label), without the features that are off."""
    kinds = [
        ('calendar', 'reminder', 'fa-bell', _('Reminder')),
        ('chores', 'chore', 'fa-list-check', _('Chore')),
        ('shopping_list', 'shopping', 'fa-cart-shopping', _('Shopping')),
        ('expense_tracker', 'expense', 'fa-wallet', _('Expense')),
        ('expiry_tracker', 'expiry', 'fa-hourglass-half', _('Expiry')),
        ('notes', 'note', 'fa-note-sticky', _('Note')),
    ]
    return [kind[1:] for kind in kinds if feature_on(kind[0])]


def _quick_add_choices(kind: str | None, money: dict) -> dict:
    """What the open form offers while typing: the categories or the tags already in use."""
    tagged = {'chore': Chore, 'shopping': ShoppingItem}.get(kind)
    return {
        'expense_categories': category_choices(money) if kind == 'expense' else [],
        'reminder_categories': reminder_categories() if kind == 'reminder' else {},
        'known_tags': tag_summary(tagged.query.all()) if tagged else [],
    }


@main_bp.route('/quick-add', methods=['POST'])
def quick_add():
    """Add one thing from the Home page. The full forms, with repeats and splits, are on each module's page."""
    kind = request.form.get('kind')
    add = _QUICK_ADD.get(kind)
    if add is None or kind not in {key for key, _icon, _label in quick_add_kinds()}:
        flash(_('That cannot be added here.'), 'error')
        return back_to('main.index', *HOME_LISTS)
    message, problem = add(sanitize_text(request.form.get('text')), parse_date(request.form.get('date')),
                           sanitize_text(request.form.get('user')))
    if problem:
        db.session.rollback()
        flash(problem, 'error')
        return back_to('main.index', *HOME_VIEW)
    flash(message, 'success')
    return back_to('main.index', *HOME_LISTS)


def _add_reminder(text, day, user):
    if not text or not day:
        return None, _('Date and title are required for reminders.')
    time = _parse_time_param(request.form.get('time'))
    save_one_off_reminder(day, time, None, None, not time, text, '', user, request.form.get('category'), None)
    return _('Reminder added.'), None


def _add_chore(text, day, user):
    if not text:
        return None, _('Write what needs doing first.')
    db.session.add(Chore(description=text, creator=user, tags=json.dumps(form_tags()), due_date=day))
    db.session.commit()
    return _('Chore added.'), None


def _add_shopping(text, _day, user):
    if not text:
        return None, _('Type an item first.')
    add_shopping_item(text, user, form_tags())
    return _('Item added.'), None


def _add_expiry(text, day, user):
    if not text or not day:
        return None, _('Give the item a name and a date.')
    db.session.add(ExpiryItem(name=text, expiry_date=day, creator=user))
    db.session.commit()
    return _('Item added.'), None


def _add_note(_text, _day, user):
    content = sanitize_html(request.form.get('text'))
    if not content.strip():
        return None, _('Write something first.')
    db.session.add(Note(content=content, creator=user))
    db.session.commit()
    return _('Note added.'), None


def _add_expense(text, day, user):
    amount = _form_number(request.form.get('amount'), 0.0)
    if not text or not amount or not _all_finite(amount):
        return None, _('Give the expense a name and an amount.')
    problem = _amount_problem(amount)
    if problem:
        return None, problem
    category = match_category(request.form.get('category'))
    remember_category(category)
    db.session.add(ExpenseEntry(date=day or date.today(), title=text, category=category, amount=amount,
                                payer=user, created_by=user or None))
    db.session.commit()
    return _('Expense added.'), None


_QUICK_ADD = {'reminder': _add_reminder, 'chore': _add_chore, 'shopping': _add_shopping, 'expiry': _add_expiry,
              'note': _add_note, 'expense': _add_expense}


# Notice

@main_bp.route('/notice', methods=['POST'])
def update_notice():
    """Change the notice, or remove it (``action=remove``, or saved empty). Removing can be undone."""
    user = sanitize_text(request.form.get('user', ''))
    if not is_admin(user):
        flash(_('Only admin can update the notice.'), 'error')
        return back_to('main.index', *HOME_LISTS)
    content = '' if request.form.get('action') == 'remove' else sanitize_html(request.form.get('content', ''))
    n = _notice()
    if n is None:
        n = Notice(content='')
        db.session.add(n)
    before, had_text = row_to_dict(n), bool((n.content or '').strip())
    n.content, n.updated_by, n.updated_at = content, user, utcnow()
    if content.strip():
        db.session.commit()
        flash(_('Notice updated.'), 'success')
    elif had_text:
        offer_undo('notice', before, _('Notice removed.'))
    else:
        db.session.rollback()
    # The strip's cross leaves an open "Add" form alone; the notice's own form closes
    keep = HOME_LISTS if request.form.get('source') == 'edit' else HOME_VIEW
    return back_to('main.index', *keep)


def _notice() -> Notice | None:
    return Notice.query.order_by(Notice.updated_at.desc()).first()


@restorer('notice')
def _restore_notice(payload: dict) -> None:
    n = _notice()
    if n is None:
        n = Notice()
        db.session.add(n)
    elif (n.content or '').strip():
        raise RestoreConflict(_('There is a newer notice, so the old one was not put back.'))
    before = row_values(Notice, payload)
    n.content, n.updated_by, n.updated_at = before['content'], before['updated_by'], before['updated_at']


# Who is home and personal status

def _family_member() -> str | None:
    """The family member a status form is for; None (with a message) for anybody else."""
    name = sanitize_text(request.form.get('name', ''))
    if name and name in (current_app.config['HOMEHUB_CONFIG'].get('family_members') or []):
        return name
    flash(_('Pick a family member at the top of the page to set a status.'), 'error')
    return None


def _remove_status(model, name: str) -> None:
    """Remove ``name``'s Home or Away, or their status text, with an Undo."""
    row = model.query.filter_by(name=name).first()
    if row is None:
        return
    before = {'table': model.__tablename__, 'row': row_to_dict(row)}
    db.session.delete(row)
    offer_undo('status', before, _('Status removed.'))


@restorer('status')
def _restore_status(payload: dict) -> None:
    model = {m.__tablename__: m for m in (HomeStatus, MemberStatus)}[payload['table']]
    before = row_values(model, payload['row'])
    row = model.query.filter_by(name=before['name']).first()
    if row is None:
        row = model()
        db.session.add(row)
    for column, value in before.items():
        if column != 'id':
            setattr(row, column, value)


@main_bp.route('/whoishome', methods=['POST'])
def who_is_home_action():
    name = _family_member()
    if name is None:
        return back_to('main.index', *HOME_VIEW)
    if request.form.get('action') == 'clear':
        _remove_status(HomeStatus, name)
    else:
        set_home_status(name, sanitize_text(request.form.get('status', '')) or 'Away')
    return back_to('main.index', *HOME_VIEW)


@main_bp.route('/status/update', methods=['POST'])
def member_status_update():
    """Set a personal status; an empty one removes it."""
    name = _family_member()
    if name is None:
        return back_to('main.index', *HOME_VIEW)
    text = sanitize_text(request.form.get('text'))
    if text:
        save_member_status(name, text)
        flash(_('Status saved.'), 'success')
    else:
        _remove_status(MemberStatus, name)
    return back_to('main.index', *HOME_VIEW)


@main_bp.route('/status/delete', methods=['POST'])
def member_status_delete():
    name = _family_member()
    if name is not None:
        _remove_status(MemberStatus, name)
    return back_to('main.index', *HOME_VIEW)

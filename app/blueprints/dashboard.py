"""Reminders: the rules for reading, changing and deleting them, and the JSON the web pages used until 0.8.

The pages are in home.py and calendar_page.py; the token API (app/api/home.py) uses the functions here too.
"""
from flask import abort, request, jsonify, current_app
from datetime import datetime, date, timedelta
from ..models import db, Reminder, RecurringReminder
from ..blueprints import main_bp
from ..clock import utcnow
from ..admin import can_modify
from ..security import sanitize_html, sanitize_text
from ..recurrence import first_on_or_after, occurrences_between, rule_interval_unit
from flask_babel import gettext as _
from ..undo import (delete_exactly, restore_row, restorer, row_to_dict, stamp, stash_undo, trash_info, trash_row,
                    valid_ids)


def _parse_date_param(value, default=None):
    if not value:
        return default
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except Exception:
        return default


def _parse_time_param(value):
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if len(raw) == 5 and raw[2] == ':':
        hh, mm = raw.split(':', 1)
        if hh.isdigit() and mm.isdigit():
            hhi, mmi = int(hh), int(mm)
            if 0 <= hhi < 24 and 0 <= mmi < 60:
                return f"{hhi:02d}:{mmi:02d}"
    return None


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {'1', 'true', 'yes', 'on'}


def _datetime_from_parts(dv, tv, *, is_end=False):
    if not dv:
        return None
    if tv:
        try:
            hh, mm = tv.split(':', 1)
            return datetime(dv.year, dv.month, dv.day, int(hh), int(mm))
        except Exception:
            return None
    if is_end:
        return datetime(dv.year, dv.month, dv.day, 23, 59, 59)
    return datetime(dv.year, dv.month, dv.day, 0, 0, 0)


def _validate_range(start_date, start_time, end_date, end_time):
    if not end_date and not end_time:
        return True, None
    if end_time and not end_date:
        return False, _('End date is required when end time is provided')
    sdt = _datetime_from_parts(start_date, start_time, is_end=False)
    edt = _datetime_from_parts(end_date, end_time, is_end=True)
    if not sdt or not edt:
        return False, _('Invalid start or end date/time')
    if edt < sdt:
        return False, _('End date/time must be the same as or after start date/time')
    return True, None


def _reminder_start_date(r: Reminder):
    return getattr(r, 'start_date', None) or r.date


def _reminder_end_date(r: Reminder):
    return getattr(r, 'end_date', None) or _reminder_start_date(r)


def reminder_categories() -> dict:
    """{key: (label, colour or None)} from reminders > categories in config.yml."""
    entries = ((current_app.config['HOMEHUB_CONFIG'].get('reminders') or {}).get('categories')) or []
    if not isinstance(entries, list):
        return {}
    return {str(e['key']): (e.get('label') or e['key'], e.get('color') or None)
            for e in entries if isinstance(e, dict) and e.get('key')}


def _reminder_category_keys() -> set:
    cfg = current_app.config.get('HOMEHUB_CONFIG') or {}
    entries = (cfg.get('reminders') or {}).get('categories') or []
    if not isinstance(entries, list):
        return set()
    return {str(e.get('key')) for e in entries if isinstance(e, dict) and e.get('key')}


def _clean_category(value):
    """Keep a reminder category only when it is one of the keys in config.yml."""
    key = value.strip() if isinstance(value, str) else ''
    return key if key and key in _reminder_category_keys() else None


def _serialize_reminder(r: Reminder):
    start_date = getattr(r, 'start_date', None) or r.date
    start_time = getattr(r, 'start_time', None)
    if start_time is None:
        start_time = getattr(r, 'time', None)
    all_day = bool(getattr(r, 'all_day', False))
    if (start_time is None or start_time == '') and not getattr(r, 'end_date', None) and not getattr(r, 'end_time', None):
        all_day = True
    return {
        'id': r.id,
        'date': r.date.strftime('%Y-%m-%d') if r.date else None,
        'time': getattr(r, 'time', None) or None,
        'start_date': start_date.strftime('%Y-%m-%d') if start_date else None,
        'start_time': start_time or None,
        'end_date': getattr(r, 'end_date', None).strftime('%Y-%m-%d') if getattr(r, 'end_date', None) else None,
        'end_time': getattr(r, 'end_time', None) or None,
        'all_day': all_day,
        'title': r.title,
        'description': r.description or '',
        'creator': r.creator or '',
        'category': getattr(r, 'category', None),
        'color': getattr(r, 'color', None),
        'recurring_id': getattr(r, 'recurring_id', None),
        'timestamp': r.timestamp.isoformat() if r.timestamp else None,
        'updated_at': getattr(r, 'updated_at', None).isoformat() if getattr(r, 'updated_at', None) else None,
        'completed_at': getattr(r, 'completed_at', None).isoformat() if getattr(r, 'completed_at', None) else None,
    }

def _serialize_recurring_rule(rr: RecurringReminder):
    interval, unit = rule_interval_unit(rr)
    return {
        'id': rr.id,
        'title': rr.title,
        'description': rr.description or '',
        'creator': rr.creator or '',
        'interval': int(interval),
        'unit': unit,
        'time': rr.time,
        'category': rr.category,
        'color': rr.color,
        'start_date': rr.start_date.strftime('%Y-%m-%d') if rr.start_date else None,
        'end_date': rr.end_date.strftime('%Y-%m-%d') if rr.end_date else None,
    }


def week_bounds(base_date: date) -> tuple:
    """Monday to Sunday of the week holding ``base_date``, as the calendar's week view uses."""
    start = base_date - timedelta(days=base_date.weekday())
    return start, start + timedelta(days=6)


def live_reminders():
    """Reminders, without any still in the calendar's old trash.

    The upgrade moves those to the shared Trash (app/migrations.py move_reminder_trash). If that step has
    not run yet, for example because it failed and is retried at the next start, they must stay hidden.
    """
    return Reminder.query.filter(Reminder.deleted_at.is_(None))


def live_reminder_or_404(reminder_id: int) -> Reminder:
    r = db.session.get(Reminder, reminder_id)
    if r is None or r.deleted_at is not None:
        abort(404)
    return r


def reminders_in_window(window_start: date, window_end: date):
    """Reminders dated in the window plus the dates recurring rules add there.

    Returns (stored rows, generated rows, rules, {rule id: [dates]}, everything sorted). Generated
    rows are unsaved Reminder objects with a negative id, as /api/reminders has always shown them.
    """
    q = live_reminders().filter(Reminder.date >= window_start, Reminder.date <= window_end)
    try:
        from sqlalchemy import case
        rows = q.order_by(
            Reminder.date.asc(),
            case((Reminder.time.is_(None), 1), (Reminder.time == '', 1), else_=0).asc(),
            Reminder.time.asc(),
            Reminder.id.asc(),
        ).all()
    except Exception:
        rows = q.order_by(Reminder.date.asc(), Reminder.id.asc()).all()
    # Generate from recurring rules within the window (without altering past)
    try:
        rules = RecurringReminder.query.all()
    except Exception:
        rules = []
    gen_rows = []
    rule_dates = {}  # rr.id -> list of dates within window
    for rr in rules:
        for d in occurrences_between(rr, window_start, window_end):
            # ensure not already present in DB rows for that date/title
            if not any((r.date == d and r.title == rr.title and r.recurring_id == rr.id) for r in rows):
                temp = Reminder(date=d, title=rr.title, description=rr.description or '', creator=rr.creator or '', time=rr.time, category=rr.category, color=rr.color)
                temp.id = -(1000000 + rr.id)  # ephemeral negative ID
                temp.recurring_id = rr.id
                gen_rows.append(temp)
            rule_dates.setdefault(rr.id, []).append(d)
    combined = rows + gen_rows
    # Sort combined
    try:
        combined.sort(key=lambda r: (r.date, (r.time is None or r.time == ''), r.time or '', r.id))
    except Exception:
        pass
    return rows, gen_rows, rules, rule_dates, combined


@main_bp.route('/api/reminders')
def api_reminders_list():
    scope = (request.args.get('scope', 'day') or 'day').lower()
    base_date = _parse_date_param(request.args.get('date'), date.today())
    if scope == 'month':
        start = base_date.replace(day=1)
        if start.month == 12:
            next_month = start.replace(year=start.year + 1, month=1, day=1)
        else:
            next_month = start.replace(month=start.month + 1, day=1)
        end = next_month - timedelta(days=1)
    elif scope == 'week':
        start, end = week_bounds(base_date)
    else:
        start = end = base_date
    rows, gen_rows, rules, rule_dates, combined = reminders_in_window(start, end)
    data = [_serialize_reminder(r) for r in combined]
    counts = {}
    categories_counts = {}
    if scope == 'month':
        # Include stored and synthesized rows in counts for calendar dots.
        # For one-time reminders with end_date, paint every day in the selected month span.
        for r in (rows + gen_rows):
            sd = _reminder_start_date(r)
            ed = _reminder_end_date(r)
            if not sd or not ed:
                continue
            if ed < sd:
                ed = sd
            dcur = sd if sd >= start else start
            dend = ed if ed <= end else end
            while dcur <= dend:
                k = dcur.strftime('%Y-%m-%d')
                counts[k] = counts.get(k, 0) + 1
                cat = getattr(r, 'category', None) or '_uncategorized'
                if k not in categories_counts:
                    categories_counts[k] = {}
                categories_counts[k][cat] = categories_counts[k].get(cat, 0) + 1
                dcur = dcur + timedelta(days=1)

    # Build recurring rules summary for UI compression
    recurring_rules = []
    for rr in rules:
        interval, unit = rule_interval_unit(rr)
        recurring_rules.append({
            'id': rr.id,
            'title': rr.title,
            'description': rr.description or '',
            'creator': rr.creator or '',
            'interval': int(interval),
            'unit': unit,
            'time': rr.time,
            'category': rr.category,
            'color': rr.color,
            'start_date': rr.start_date.strftime('%Y-%m-%d') if rr.start_date else None,
            'end_date': rr.end_date.strftime('%Y-%m-%d') if rr.end_date else None,
            'dates': [d.strftime('%Y-%m-%d') for d in rule_dates.get(rr.id, [])],
        })
    return jsonify({
        'ok': True,
        'scope': scope,
        'date': base_date.strftime('%Y-%m-%d'),
        'reminders': data,
        'counts': counts,
        'categories_counts': categories_counts,
        'recurring_rules': recurring_rules,
    })


_RULE_COPY_FIELDS = ('title', 'description', 'creator', 'frequency', 'monthly_mode', 'interval', 'unit',
                     'time', 'category', 'color', 'start_date', 'end_date')


def _stash_reminder_rule(snapshot: dict, successor: RecurringReminder | None = None, trash: dict | None = None) -> str:
    return stash_undo('reminder_rule', {
        'rule': snapshot,
        'successor_id': successor.id if successor else None,
        'successor_timestamp': stamp(successor),
    }, trash)


def trash_reminder(r: Reminder, deleted_by: str, message: str | None = None, commit: bool = True) -> str | None:
    """Move a one-off reminder to the trash (restorable for 7 days). Commits unless ``commit`` is False.
    None when another request deleted it first."""
    day = r.start_date or r.date
    label = f'{r.title} ({day.isoformat()})' if day else r.title
    return trash_row('reminder', r, trash_info('reminders', label, r.creator, deleted_by), message, commit=commit)


def trash_reminder_rule(rr: RecurringReminder, deleted_by: str) -> str:
    """Move a whole recurring reminder, every date of it, to the trash. Commits; returns the Undo token."""
    snapshot = row_to_dict(rr)
    trash = trash_info('reminders', rr.title, rr.creator, deleted_by)
    if not delete_exactly(rr):
        db.session.rollback()
        return None
    return _stash_reminder_rule(snapshot, trash=trash)


@restorer('reminder')
def _restore_reminder(payload: dict) -> None:
    # A reminder deleted while still in the calendar's old trash comes back as a live reminder
    restore_row(Reminder, payload['row'], deleted_at=None)


@restorer('reminder_rule')
def _restore_reminder_rule(payload: dict) -> None:
    # The rule an edit continued as, unless its id belongs to another rule by now
    successor = db.session.get(RecurringReminder, payload['successor_id']) if payload.get('successor_id') else None
    if successor is not None and stamp(successor) == payload.get('successor_timestamp'):
        db.session.delete(successor)
        db.session.flush()
    restore_row(RecurringReminder, payload['rule'])


@main_bp.route('/api/recurring_rules/<int:rid>', methods=['PATCH', 'DELETE'])
def api_recurring_rules_update_delete(rid):
    rr = db.get_or_404(RecurringReminder, rid)
    payload = request.get_json(silent=True) or {}
    user = sanitize_text(payload.get('creator', ''))
    if not can_modify(user, rr.creator or ''):
        return jsonify({'ok': False, 'error': _('Not allowed')}), 403
    if request.method == 'DELETE':
        return jsonify(delete_reminder_rule(rr, user, everything=payload.get('scope') == 'all'))
    answer = change_reminder_rule(rr, payload)
    return jsonify(answer), 200 if answer['ok'] else 400


# Editing or deleting a recurring reminder never rewrites the past. Occurrences are worked out from the
# rule each time, so changing or removing the rule itself would also change every earlier date. A rule that
# has already started is ended yesterday instead, and an edit continues as a new rule from today.
# Every change hands back a token the page offers as Undo.

def rule_has_past(rr: RecurringReminder) -> bool:
    return bool(rr.start_date and rr.start_date < date.today())


def delete_reminder_rule(rr: RecurringReminder, user: str, everything: bool = False) -> dict:
    """Stop a recurring reminder; ``everything`` removes its past dates too, as for one that never started."""
    if everything or not rule_has_past(rr):
        return {'ok': True, 'ended': False, 'undo_token': trash_reminder_rule(rr, user)}
    before = row_to_dict(rr)
    yesterday = date.today() - timedelta(days=1)
    if not rr.end_date or rr.end_date > yesterday:
        rr.end_date = yesterday
        db.session.commit()
    return {'ok': True, 'ended': True, 'undo_token': _stash_reminder_rule(before)}


def change_reminder_rule(rr: RecurringReminder, payload: dict) -> dict:
    """Apply the fields in ``payload``; {'ok': False, 'error': ...} when they leave no dates to show."""
    today = date.today()
    yesterday = today - timedelta(days=1)
    has_past = rule_has_past(rr)
    before = row_to_dict(rr)
    current = {name: getattr(rr, name) for name in _RULE_COPY_FIELDS}
    current['interval'], current['unit'] = rule_interval_unit(rr)
    new = dict(current)
    if 'title' in payload: new['title'] = sanitize_text(payload.get('title') or rr.title)
    if 'description' in payload: new['description'] = sanitize_html(payload.get('description') or '')
    if 'time' in payload: new['time'] = _parse_time_param(payload.get('time'))
    if 'category' in payload: new['category'] = _clean_category(payload.get('category'))
    if 'color' in payload: new['color'] = sanitize_text(payload.get('color')) or None
    interval = payload.get('interval')
    try:
        interval = int(interval) if interval is not None else None
    except Exception:
        interval = None
    if interval and interval >= 1: new['interval'] = interval
    unit = (payload.get('unit') or '').lower()
    if unit in {'day','week','month','year'}: new['unit'] = unit
    def _pd(s):
        try:
            return datetime.strptime(s, '%Y-%m-%d').date() if s else None
        except Exception:
            return None
    if 'start_date' in payload:
        sd = _pd(payload.get('start_date'))
        if sd: new['start_date'] = sd
    if 'end_date' in payload:
        new['end_date'] = _pd(payload.get('end_date'))

    changed = {name for name in _RULE_COPY_FIELDS if (new[name] or None) != (current[name] or None)}
    if not changed:
        return {'ok': True, 'rule': _serialize_recurring_rule(rr), 'split': False}

    if not has_past:
        # Nothing has happened yet, so the rule itself can change
        for name in changed:
            setattr(rr, name, new[name])
        if 'start_date' in changed:
            # A new start date sets its own day of the month
            rr.anchor_day = None
        db.session.commit()
        return {'ok': True, 'rule': _serialize_recurring_rule(rr), 'split': False,
                'undo_token': _stash_reminder_rule(before)}

    ended = bool(rr.end_date and rr.end_date < today)
    already_ended = {'ok': False, 'error': _('This recurring reminder has already ended, and its past dates are kept as they were. Set a later end date to continue it.')}
    if changed == {'end_date'} and (not ended or (new['end_date'] and new['end_date'] < rr.end_date)):
        # A rule still running takes whatever end it is given. One that has ended can only end
        # earlier here: a later end must not bring back the days since it stopped.
        rr.end_date = new['end_date']
        db.session.commit()
        return {'ok': True, 'rule': _serialize_recurring_rule(rr), 'split': False,
                'undo_token': _stash_reminder_rule(before)}

    if new['end_date'] and new['end_date'] < today:
        return already_ended
    if ended and 'end_date' not in changed:
        # Its end is still in the past, so the edit could only change dates that are history
        return already_ended

    # The new settings continue from today on their own schedule; the old rule keeps the past
    successor = RecurringReminder(**new)
    # Keep the rule's day of the month: its first date from today may be a shortened month end
    # (the 31st falling on Nov 30), and later months should still go back to the 31st
    successor.anchor_day = new['start_date'].day if 'start_date' in changed else (rr.anchor_day or rr.start_date.day)
    successor.start_date = first_on_or_after(successor, today)
    if successor.start_date is None:
        return {'ok': False, 'error': _('With these settings there are no dates left from today. Choose a later end date.')}
    if successor.unit not in ('month', 'year') or successor.anchor_day <= successor.start_date.day:
        successor.anchor_day = None
    successor.effective_from = successor.start_date
    if not rr.end_date or rr.end_date > yesterday:
        rr.end_date = yesterday
    db.session.add(successor)
    db.session.commit()
    return {'ok': True, 'rule': _serialize_recurring_rule(successor), 'split': True,
            'undo_token': _stash_reminder_rule(before, successor)}


def save_one_off_reminder(start_d, start_t, end_d, end_t, all_day, title, description, creator, category, color) -> Reminder:
    """Add a reminder that does not repeat and commit. Text must already be sanitised; category and color are cleaned here."""
    r = Reminder(
        date=start_d,
        time=start_t,
        start_date=start_d,
        start_time=start_t,
        end_date=end_d,
        end_time=end_t,
        all_day=all_day,
        title=title,
        description=description,
        creator=creator,
    )
    if hasattr(r, 'category'):
        r.category = _clean_category(category)
    if hasattr(r, 'color'):
        r.color = sanitize_text(color) if color else None
    db.session.add(r)
    db.session.commit()
    return r


@main_bp.route('/api/reminders', methods=['POST'])
def api_reminders_create():
    payload = request.get_json(silent=True) or {}
    title = sanitize_text(payload.get('title', ''))
    creator = sanitize_text(payload.get('creator', ''))
    description = sanitize_html(payload.get('description', ''))
    if not title:
        return jsonify({'ok': False, 'error': _('Title required')}), 400
    start_d = _parse_date_param(payload.get('start_date'), None) or _parse_date_param(payload.get('date'), None)
    if not start_d:
        return jsonify({'ok': False, 'error': _('Invalid date')}), 400
    all_day = False
    start_t = _parse_time_param(payload.get('start_time'))
    if start_t is None:
        start_t = _parse_time_param(payload.get('time'))
    end_d = _parse_date_param(payload.get('end_date'), None)
    end_t = _parse_time_param(payload.get('end_time'))
    if (start_t is None or start_t == '') and not end_d and not end_t:
        all_day = True
    ok, err = _validate_range(start_d, start_t, end_d, end_t)
    if not ok:
        return jsonify({'ok': False, 'error': err}), 400
    # Recurring support (optional)
    recur = payload.get('recurring')
    if recur and isinstance(recur, dict):
        # New shape: interval+unit; support legacy 'frequency' for compatibility
        interval = recur.get('interval')
        try:
            interval = int(interval)
        except Exception:
            interval = None
        if not interval or interval < 1:
            interval = 1
        unit = (recur.get('unit') or '').lower()
        if unit not in {'day','week','month','year'}:
            # legacy path
            freq = sanitize_text(recur.get('frequency') or 'daily')
            unit = 'day' if freq == 'daily' else ('week' if freq == 'weekly' else 'month')
        end_s = recur.get('end_date'); end_d = _parse_date_param(end_s, None)
        rr = RecurringReminder(title=title, description=description, creator=creator,
                               interval=interval, unit=unit,
                               frequency=None, monthly_mode=None,
                               time=start_t, category=_clean_category(payload.get('category')),
                               color=sanitize_text(payload.get('color')) or None,
                               start_date=start_d, end_date=end_d, effective_from=start_d)
        db.session.add(rr)
        db.session.commit()
        return jsonify({'ok': True, 'recurring_id': rr.id})
    r = save_one_off_reminder(start_d, start_t, end_d, end_t, all_day, title, description, creator,
                              payload.get('category'), payload.get('color'))
    return jsonify({'ok': True, 'reminder': _serialize_reminder(r)})


def apply_reminder_changes(r: Reminder, payload: dict) -> str | None:
    """Apply the fields in ``payload`` to a reminder, as the calendar's edit does; nothing is committed.

    Returns the message to show when the dates or times don't fit together (the changes are then not
    meant to be saved), else None. A key sent as null keeps the current value.
    """
    if 'title' in payload:
        title = sanitize_text(payload['title'])
        if title:
            r.title = title
    if 'description' in payload:
        r.description = sanitize_html(payload['description'])
    new_start_d = getattr(r, 'start_date', None) or r.date
    if 'start_date' in payload:
        new_start_d = _parse_date_param(payload.get('start_date'), new_start_d)
    elif 'date' in payload:
        new_start_d = _parse_date_param(payload.get('date'), new_start_d)

    new_start_t = getattr(r, 'start_time', None)
    if new_start_t is None:
        new_start_t = getattr(r, 'time', None)
    if 'start_time' in payload:
        raw_start_t = payload.get('start_time')
        if raw_start_t is None:
            new_start_t = getattr(r, 'start_time', None) or getattr(r, 'time', None)
        else:
            parsed_start_t = _parse_time_param(raw_start_t)
            if parsed_start_t is not None:
                new_start_t = parsed_start_t
    elif 'time' in payload:
        raw_time = payload.get('time')
        if raw_time is None:
            new_start_t = getattr(r, 'start_time', None) or getattr(r, 'time', None)
        else:
            parsed_time = _parse_time_param(raw_time)
            if parsed_time is not None:
                new_start_t = parsed_time

    new_end_d = getattr(r, 'end_date', None)
    if 'end_date' in payload:
        raw_end_d = payload.get('end_date')
        if raw_end_d is None:
            new_end_d = getattr(r, 'end_date', None)
        else:
            parsed_end_d = _parse_date_param(raw_end_d, None)
            if parsed_end_d is not None:
                new_end_d = parsed_end_d
            else:
                new_end_d = getattr(r, 'end_date', None)

    new_end_t = getattr(r, 'end_time', None)
    if 'end_time' in payload:
        raw_end_t = payload.get('end_time')
        if raw_end_t is None:
            new_end_t = getattr(r, 'end_time', None)
        else:
            parsed_end_t = _parse_time_param(raw_end_t)
            if parsed_end_t is not None:
                new_end_t = parsed_end_t
            else:
                new_end_t = getattr(r, 'end_time', None)

    all_day = (new_start_t is None or new_start_t == '') and not new_end_d and not new_end_t

    ok, err = _validate_range(new_start_d, new_start_t, new_end_d, new_end_t)
    if not ok:
        return err

    r.date = new_start_d
    if hasattr(r, 'time'):
        r.time = new_start_t
    if hasattr(r, 'start_date'):
        r.start_date = new_start_d
    if hasattr(r, 'start_time'):
        r.start_time = new_start_t
    if hasattr(r, 'end_date'):
        r.end_date = new_end_d
    if hasattr(r, 'end_time'):
        r.end_time = new_end_t
    if hasattr(r, 'all_day'):
        r.all_day = bool(all_day)
    if hasattr(r, 'category') and 'category' in payload:
        r.category = _clean_category(payload.get('category'))
    if hasattr(r, 'color') and 'color' in payload:
        r.color = sanitize_text(payload.get('color')) if payload.get('color') else None
    return None


@main_bp.route('/api/reminders/<int:rid>', methods=['PATCH'])
def api_reminders_update(rid):
    r = live_reminder_or_404(rid)
    payload = request.get_json(silent=True) or {}
    user = sanitize_text(payload.get('creator', ''))
    if not can_modify(user, r.creator or ''):
        return jsonify({'ok': False, 'error': _('Not allowed')}), 403
    err = apply_reminder_changes(r, payload)
    if err:
        return jsonify({'ok': False, 'error': err}), 400
    db.session.commit()
    return jsonify({'ok': True, 'reminder': _serialize_reminder(r)})


@main_bp.route('/api/reminders/<int:rid>/done', methods=['POST'])
def api_reminder_mark_done(rid):
    r = live_reminder_or_404(rid)
    payload = request.get_json(silent=True) or {}
    user = sanitize_text(payload.get('creator', ''))
    if not can_modify(user, r.creator or ''):
        return jsonify({'ok': False, 'error': _('Not allowed')}), 403
    r.completed_at = utcnow()
    db.session.commit()
    return jsonify({'ok': True})


@main_bp.route('/api/reminders/<int:rid>/undo', methods=['POST'])
def api_reminder_mark_undo(rid):
    r = live_reminder_or_404(rid)
    payload = request.get_json(silent=True) or {}
    user = sanitize_text(payload.get('creator', ''))
    if not can_modify(user, r.creator or ''):
        return jsonify({'ok': False, 'error': _('Not allowed')}), 403
    r.completed_at = None
    db.session.commit()
    return jsonify({'ok': True, 'reminder': _serialize_reminder(r)})


@main_bp.route('/api/reminders/<int:rid>/snooze', methods=['POST'])
def api_reminder_snooze(rid):
    r = live_reminder_or_404(rid)
    payload = request.get_json(silent=True) or {}
    user = sanitize_text(payload.get('creator', ''))
    if not can_modify(user, r.creator or ''):
        return jsonify({'ok': False, 'error': _('Not allowed')}), 403

    minutes = payload.get('minutes')
    days = payload.get('days')
    try:
        minutes = int(minutes) if minutes is not None else 0
    except Exception:
        minutes = 0
    try:
        days = int(days) if days is not None else 0
    except Exception:
        days = 0
    if minutes <= 0 and days <= 0:
        days = 1
    delta = timedelta(days=days, minutes=minutes)

    sd = getattr(r, 'start_date', None) or r.date
    st = getattr(r, 'start_time', None)
    if st is None:
        st = getattr(r, 'time', None)
    ed = getattr(r, 'end_date', None)
    et = getattr(r, 'end_time', None)

    if st:
        sdt = _datetime_from_parts(sd, st)
        ndt = sdt + delta
        r.date = ndt.date()
        r.time = ndt.strftime('%H:%M')
        if hasattr(r, 'start_date'):
            r.start_date = ndt.date()
        if hasattr(r, 'start_time'):
            r.start_time = ndt.strftime('%H:%M')
        if ed:
            edt = _datetime_from_parts(ed, et, is_end=not bool(et))
            nedt = edt + delta
            if hasattr(r, 'end_date'):
                r.end_date = nedt.date()
            if hasattr(r, 'end_time'):
                r.end_time = et and nedt.strftime('%H:%M') or None
    else:
        # Date-only reminder snooze shifts by whole days.
        day_shift = delta.days if delta.days > 0 else 1
        r.date = sd + timedelta(days=day_shift)
        r.time = None
        if hasattr(r, 'start_date'):
            r.start_date = r.date
        if hasattr(r, 'start_time'):
            r.start_time = None
        if ed and hasattr(r, 'end_date'):
            r.end_date = ed + timedelta(days=day_shift)
        if hasattr(r, 'end_time'):
            r.end_time = et

    if hasattr(r, 'all_day'):
        r.all_day = (not getattr(r, 'start_time', None)) and (not getattr(r, 'end_date', None)) and (not getattr(r, 'end_time', None))
    db.session.commit()
    return jsonify({'ok': True, 'reminder': _serialize_reminder(r)})


@main_bp.route('/api/reminders', methods=['DELETE'])
def api_reminders_delete_bulk():
    """Move reminders to the trash (the Trash page); the answer carries one Undo token for all of them."""
    payload = request.get_json(silent=True) or {}
    ids = payload.get('ids') or []
    user = sanitize_text(payload.get('creator', ''))
    if not isinstance(ids, list) or not ids:
        return jsonify({'ok': False, 'error': _('No ids provided')}), 400
    tokens = []
    dates = set()
    # Every reminder and its Undo are committed together, after all ids are checked
    for rid in valid_ids(ids):
        r = db.session.get(Reminder, rid)
        if not r:
            continue
        if can_modify(user, r.creator or ''):
            day = r.date.strftime('%Y-%m-%d') if r.date else None
            token = trash_reminder(r, user, commit=False)
            if token:
                tokens.append(token)
                if day:
                    dates.add(day)
    undo_token = None
    if len(tokens) == 1:
        undo_token = tokens[0]
    elif tokens:
        undo_token = stash_undo('trash_batch', {'tokens': tokens}, commit=False)
    db.session.commit()
    return jsonify({'ok': True, 'deleted': len(tokens), 'dates': sorted(dates), 'undo_token': undo_token})

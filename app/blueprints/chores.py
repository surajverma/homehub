from flask import render_template, request, current_app, jsonify, flash, session
from flask_babel import gettext as _
from datetime import datetime, date, timedelta
from ..models import db, Chore, RecurringChore
from ..blueprints import main_bp, json_error_response
from ..admin import is_admin, can_modify
from ..pages import (DONE_PAGE_SIZE, back_to, came_from, day_name, form_tags, number_arg, plain, selected_tags, tag_summary,
                     with_any_tag)
from ..security import sanitize_text
from ..recurrence import next_occurrence as _next_occurrence, first_on_or_after as _next_due_on_or_after, serialized
from ..undo import (delete_exactly, offer_undo, restore_row, restorer, row_restorer, row_to_dict, same_record, stamp,
                    stash_undo, trash_info, trash_row)
from types import SimpleNamespace
import json


def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except Exception:
        return None


def _recurring_chores_in_order():
    """Chores made by recurring rules, each rule's active one first (the earliest due, then the newest)."""
    return (
        Chore.query
        .filter(Chore.recurring_id.isnot(None))
        .order_by(Chore.recurring_id.asc(), Chore.due_date.asc(), Chore.timestamp.desc())
    )


def active_recurring_chore(rule_id: int) -> Chore | None:
    """The chore that _ensure_current_recurring_chores keeps up to date for a rule; any other is an old copy."""
    return _recurring_chores_in_order().filter(Chore.recurring_id == rule_id).first()


@serialized
def _ensure_current_recurring_chores(today: date | None = None):
    today = today or date.today()
    rules = RecurringChore.query.all()
    active_rows = _recurring_chores_in_order().all()
    active_by_rule: dict[int, Chore] = {}
    for row in active_rows:
        if row.recurring_id is None or row.recurring_id in active_by_rule:
            continue
        active_by_rule[row.recurring_id] = row
    changed = False
    for rule in rules:
        active = active_by_rule.get(rule.id)
        # A chore ticked off early is due on a later date; don't pull it back to an earlier one
        completed_through = rule.last_generated_date if active and rule.last_generated_date else today
        next_due = _next_due_on_or_after(rule, max(today, completed_through))
        if next_due is None:
            if active and not active.done:
                active.done = True
                changed = True
            continue
        if active:
            if active.description != rule.description:
                active.description = rule.description
                changed = True
            if active.creator != rule.creator:
                active.creator = rule.creator
                changed = True
            rule_tags = rule.tags or '[]'
            if active.tags != rule_tags:
                active.tags = rule_tags
                changed = True
            if active.due_date != next_due:
                active.due_date = next_due
                changed = True
            if active.done:
                active.done = False
                changed = True
        else:
            db.session.add(Chore(
                description=rule.description,
                creator=rule.creator,
                tags=rule.tags or '[]',
                due_date=next_due,
                recurring_id=rule.id,
                done=False,
            ))
            changed = True
        if rule.last_generated_date != next_due:
            rule.last_generated_date = next_due
            changed = True
    if changed:
        db.session.commit()


def _request_user() -> str:
    return sanitize_text(request.form.get('user', ''))


def _ensure_app_setting_table():
    db.session.execute(db.text("CREATE TABLE IF NOT EXISTS app_setting (key TEXT PRIMARY KEY, value TEXT)"))
    db.session.commit()


def chores_on_home() -> bool:
    """Whether Up next on the Home page includes chores: the admin's choice on the chores page, then
    show_chores_on_homepage in config.yml, then yes."""
    toggles = (current_app.config.get('HOMEHUB_CONFIG') or {}).get('feature_toggles') or {}
    value = None
    try:
        _ensure_app_setting_table()
        value = db.session.execute(
            db.text("SELECT value FROM app_setting WHERE key='show_chores_on_homepage'")).scalar()
    except Exception:
        current_app.logger.exception('Could not read the chores setting for the Home page')
    if value is None:
        return bool(toggles.get('show_chores_on_homepage', True))
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _set_show_chores_on_homepage(enabled: bool):
    _ensure_app_setting_table()
    db.session.execute(
        db.text("INSERT INTO app_setting(key,value) VALUES('show_chores_on_homepage', :v) ON CONFLICT(key) DO UPDATE SET value=excluded.value"),
        {'v': '1' if enabled else '0'}
    )
    db.session.commit()


def _ticked_for_now(chore: Chore, rule: RecurringChore | None, today: date) -> bool:
    """True when this round of a recurring chore is already ticked off: it is due on a later round.

    The round in play is the rule's first date on or after today. It can be ticked once, early
    or late; ticking moves the chore to the round after it, where it waits until that date.
    """
    if rule is None or chore.done or not chore.due_date:
        return False
    current = _next_due_on_or_after(rule, today)
    return current is not None and chore.due_date > current


# The part of the address that says which chores are shown, kept after a change
_VIEW = ('tag', 'show')


def _chore_form(chore: Chore | None = None, rule: RecurringChore | None = None, **typed) -> SimpleNamespace:
    """What the add form (no arguments) or the edit form of a chore starts with; ``typed`` replaces values
    when a form comes back with a problem."""
    source = rule or chore
    form = {
        'chore_id': chore.id if chore else '',
        'rule_id': rule.id if rule else '',
        'description': source.description if source else '',
        'tags': chore_tags(source.tags) if source else [],
        'due_date': chore.due_date if chore and not rule else None,
        'is_recurring': rule is not None,
        'interval': rule.interval or 1 if rule else 1,
        'unit': rule.unit or 'day' if rule else 'day',
        'start_date': rule.start_date if rule else None,
        'end_date': rule.end_date if rule else None,
    }
    form.update(typed)
    return SimpleNamespace(**form)


def _list_order(chore: Chore, ticked: bool, today: date) -> tuple:
    """Open chores: overdue and today first, then those without a date, then later ones by date."""
    if ticked or (chore.due_date and chore.due_date > today):
        return 2, chore.due_date or date.max
    if chore.due_date:
        return 0, chore.due_date
    return 1, date.min


def _render_chores_page(editing: int | None = None, form: SimpleNamespace | None = None):
    """The chores page. ``editing``: the chore shown as a form; ``form``: what was typed in a form that
    had a problem (the edit form when it has a chore, otherwise the add form)."""
    today = date.today()
    _ensure_current_recurring_chores(today)
    chores = Chore.query.order_by(Chore.timestamp.desc()).all()
    rules = {rule.id: rule for rule in RecurringChore.query.all()}
    ticked_ids = {c.id for c in chores if c.recurring_id and _ticked_for_now(c, rules.get(c.recurring_id), today)}
    tags = selected_tags()
    shown = with_any_tag(chores, tags)
    done = [c for c in shown if c.done]
    show = number_arg('show', DONE_PAGE_SIZE)
    edit_form = None
    if form is not None and form.chore_id:
        editing, edit_form = int(form.chore_id), form
    elif editing:
        chore = db.session.get(Chore, editing)
        edit_form = _chore_form(chore, rules.get(chore.recurring_id)) if chore else None
    return render_template(
        'chores.html',
        open_chores=sorted((c for c in shown if not c.done), key=lambda c: _list_order(c, c.id in ticked_ids, today)),
        done=done[:show],
        done_total=len(done),
        next_show=show + DONE_PAGE_SIZE,
        rules=rules,
        ticked_ids=ticked_ids,
        all_tags=tag_summary(chores),
        tags=tags,
        editing=editing if edit_form else None,
        edit_form=edit_form,
        add_form=form if form is not None and not form.chore_id else _chore_form(),
        show_chores_on_homepage=chores_on_home(),
        today_date=today,
        config=current_app.config['HOMEHUB_CONFIG'],
    )


@main_bp.route('/chores', methods=['GET', 'POST'])
def chores():
    if request.method == 'POST':
        chore_id = request.form.get('chore_id', type=int)
        recurring_rule_id = request.form.get('recurring_rule_id', type=int)
        description = sanitize_text(request.form['description'])
        creator = sanitize_text(request.form['creator'])
        user = _request_user()
        tags_list = form_tags()
        if not description:
            flash(_('Write what needs doing first.'), 'error')
            return back_to('main.chores', *_VIEW)
        is_recurring = request.form.get('is_recurring') in ('1', 'on', 'true', 'yes')
        if is_recurring:
            try:
                interval = max(1, int(request.form.get('rec_interval') or 1))
            except Exception:
                interval = 1
            unit = sanitize_text(request.form.get('rec_unit', 'day')).lower()
            if unit not in ('day', 'week', 'month', 'year'):
                unit = 'day'
            start_date = _parse_date(request.form.get('rec_start_date')) or date.today()
            end_date = _parse_date(request.form.get('rec_end_date'))
            problem = None
            if end_date and end_date < start_date:
                problem = _('Recurring chore end date cannot be before the start date.')
            elif end_date and end_date < date.today():
                problem = _('Recurring chore ends in the past. Choose a future end date to create an active chore.')
            if problem:
                flash(problem, 'error')
                return _render_chores_page(form=_chore_form(
                    description=description, tags=tags_list, is_recurring=True, interval=interval, unit=unit,
                    start_date=start_date, end_date=end_date, chore_id=chore_id or '', rule_id=recurring_rule_id or '',
                ))
            if recurring_rule_id:
                rule = db.get_or_404(RecurringChore, recurring_rule_id)
                if not can_modify(user, rule.creator or ''):
                    flash(_('Not allowed to update recurring rule.'), 'error')
                    return back_to('main.chores', *_VIEW)
                snapshot = _chore_rule_snapshot(rule)
                rule.description = description
                rule.tags = json.dumps(tags_list)
                rule.interval = interval
                rule.unit = unit
                rule.start_date = start_date
                rule.end_date = end_date
                next_due = _next_due_on_or_after(rule, date.today())
                active = Chore.query.filter_by(recurring_id=rule.id).order_by(Chore.timestamp.desc()).first()
                if active and next_due is not None:
                    active.description = description
                    active.creator = rule.creator
                    active.tags = json.dumps(tags_list)
                    active.due_date = next_due
                    active.done = False
                rule.last_generated_date = next_due
                db.session.commit()
                offer_undo('chore_rule', snapshot, _('Recurring chore updated.'))
            else:
                rule = RecurringChore(
                    description=description,
                    creator=creator,
                    tags=json.dumps(tags_list),
                    interval=interval,
                    unit=unit,
                    start_date=start_date,
                    end_date=end_date,
                )
                db.session.add(rule)
                db.session.commit()
                next_due = _next_due_on_or_after(rule, date.today())
                if next_due is not None:
                    db.session.add(Chore(
                        description=description,
                        creator=creator,
                        tags=json.dumps(tags_list),
                        due_date=next_due,
                        recurring_id=rule.id,
                        done=False,
                    ))
                    rule.last_generated_date = next_due
                    db.session.commit()
                flash(_('Recurring chore added.'), 'success')
        else:
            if recurring_rule_id:
                # "Recurring" was unticked: the chore stays as a one-off, its schedule goes to the trash
                rule = db.get_or_404(RecurringChore, recurring_rule_id)
                if not can_modify(user, rule.creator or ''):
                    flash(_('Not allowed to delete recurring rule.'), 'error')
                    return back_to('main.chores', *_VIEW)
                kept = db.session.get(Chore, chore_id) if chore_id else None
                if kept is not None and kept.recurring_id == rule.id:
                    kept.description = description
                    kept.tags = json.dumps(tags_list)
                    trash_chore_rule(rule, user, _('%(chore)s is now a one-off chore. Its recurring schedule went to the trash.',
                                                   chore=plain(description)), kept=kept)
                    return back_to('main.chores', *_VIEW)
                trash_chore_rule(rule, user, _('Recurring chore %(chore)s moved to the trash.', chore=plain(rule.description)))
                chore_id = None
            if chore_id:
                chore = db.get_or_404(Chore, chore_id)
                if not can_modify(user, chore.creator or ''):
                    flash(_('Not allowed to update chore.'), 'error')
                    return back_to('main.chores', *_VIEW)
                chore.description = description
                chore.tags = json.dumps(tags_list)
                # Only a form that shows the date may change it
                if 'due_date' in request.form:
                    chore.due_date = _parse_date(request.form['due_date'])
                db.session.commit()
                flash(_('Chore updated.'), 'success')
            else:
                chore = Chore(description=description, creator=creator, tags=json.dumps(tags_list),
                              due_date=_parse_date(request.form.get('due_date')))
                db.session.add(chore)
                db.session.commit()
                flash(_('Chore added.'), 'success')
        return back_to('main.chores', *_VIEW)
    return _render_chores_page(editing=number_arg('edit'))


@main_bp.route('/chores/edit/<int:chore_id>')
def edit_chore(chore_id):
    """The address of the edit form before 0.8 (now /chores?edit=ID); bookmarks and links still work."""
    chore = db.get_or_404(Chore, chore_id)
    user = request.args.get('user')
    if not user:
        user = request.args.get('creator')
    user = sanitize_text(user or '')
    creator = (chore.creator or '')
    if not can_modify(user, creator):
        flash(_('Not allowed to edit chore.'), 'error')
        return back_to('main.chores', *_VIEW)
    return _render_chores_page(editing=chore.id)


@main_bp.route('/chores/settings', methods=['POST'])
def chores_settings():
    if current_app.config['HOMEHUB_CONFIG'].get('password_hash') and not session.get('authed'):
        flash(_('Only admin can update chore settings.'), 'error')
        return back_to('main.chores', *_VIEW)
    if not is_admin(sanitize_text(request.form.get('user', ''))):
        flash(_('Only admin can update chore settings.'), 'error')
        return back_to('main.chores', *_VIEW)
    enabled = request.form.get('show_chores_on_homepage') in ('1', 'on', 'true', 'yes')
    _set_show_chores_on_homepage(enabled)
    flash(_('Chore settings updated.'), 'success')
    return back_to('main.chores', *_VIEW)


@main_bp.route('/chores/recurring/delete/<int:rule_id>', methods=['POST'])
def delete_recurring_chore(rule_id):
    rule = db.get_or_404(RecurringChore, rule_id)
    user = _request_user()
    if not can_modify(user, rule.creator or ''):
        flash(_('Not allowed to delete recurring rule.'), 'error')
        return back_to('main.chores', *_VIEW)
    trash_chore_rule(rule, user, _('Recurring chore %(chore)s moved to the trash.', chore=plain(rule.description)))
    return back_to('main.chores', *_VIEW)


@serialized
def trash_chore_rule(rule: RecurringChore, deleted_by: str, message: str | None = None, kept: Chore | None = None) -> str:
    """Move a recurring chore and the chores it made to the trash (restorable for 7 days). Commits.

    ``kept``: one of its chores that stays, as a one-off (the edit form's "recurring" unticked). A restore
    links it back to the rule. Holds the generation lock from the snapshot to the commit, so no chore
    made in between is lost.
    """
    if kept is not None:
        kept.recurring_id = None
        db.session.flush()
    snapshot = _chore_rule_snapshot(rule)
    if kept is not None:
        snapshot['kept_chore'] = {'id': kept.id, 'timestamp': stamp(kept)}
    trash = trash_info('chores', rule.description, rule.creator, deleted_by)
    if not delete_exactly(rule):
        db.session.rollback()
        if message is not None:
            flash(_('That was already deleted.'), 'info')
        return None
    Chore.query.filter_by(recurring_id=snapshot['rule']['id']).delete()
    if message is not None:
        return offer_undo('chore_rule', snapshot, message, trash=trash)
    return stash_undo('chore_rule', snapshot, trash)


def trash_chore(chore: Chore, deleted_by: str, message: str | None = None) -> str:
    """Move a one-off chore to the trash (restorable for 7 days). Commits."""
    return trash_row('chore', chore, trash_info('chores', chore.description, chore.creator, deleted_by), message)


row_restorer('chore', Chore)


def _chore_rule_snapshot(rule: RecurringChore) -> dict:
    """The rule and the chores it made, for undo."""
    rows = Chore.query.filter_by(recurring_id=rule.id).all()
    return {'rule': row_to_dict(rule), 'chores': [row_to_dict(c) for c in rows]}


@restorer('chore_rule')
@serialized
def _restore_chore_rule(payload: dict) -> None:
    rule_data = payload['rule']
    current = db.session.get(RecurringChore, rule_data['id'])
    # If another rule has taken this id since the delete, its chores are not ours to remove
    if current is None or same_record(current, rule_data):
        Chore.query.filter_by(recurring_id=rule_data['id']).delete(synchronize_session=False)
        db.session.flush()
        db.session.expire_all()
    rule = restore_row(RecurringChore, rule_data)
    for data in payload['chores']:
        restore_row(Chore, data, recurring_id=rule.id)
    # The chore kept as a one-off when "recurring" was unticked goes back to its schedule
    kept = payload.get('kept_chore')
    if kept:
        chore = db.session.get(Chore, kept['id'])
        if chore is not None and chore.recurring_id is None and stamp(chore) == kept.get('timestamp'):
            chore.recurring_id = rule.id


@restorer('chore_done')
@serialized
def _restore_chore_done(payload: dict) -> None:
    chore = db.session.get(Chore, payload['chore_id'])
    # Only the chore that was ticked; its id may belong to another one by now
    if chore is None or chore.recurring_id != payload['rule_id'] or stamp(chore) != payload.get('chore_timestamp'):
        return
    rule = db.session.get(RecurringChore, payload['rule_id'])
    if rule is None or stamp(rule) != payload.get('rule_timestamp'):
        return
    chore.due_date = date.fromisoformat(payload['due_date'])
    chore.done = bool(payload['done'])
    last = payload.get('last_generated_date')
    rule.last_generated_date = date.fromisoformat(last) if last else None


def recurring_chore_ticked(chore: Chore, rule: RecurringChore, today: date) -> bool:
    """True when the current round of a recurring chore is already ticked off (or the chore is done for good)."""
    return bool(chore.done) or _ticked_for_now(chore, rule, today)


def reopen_recurring_chore(chore: Chore, rule: RecurringChore, today: date) -> date | None:
    """Take back the tick on a recurring chore; returns the date it is due on again and commits.

    None when the rule has ended, and then nothing is changed.
    """
    current = _next_due_on_or_after(rule, today)
    if current is None:
        return None
    reopened = chore.due_date if chore.done else current
    chore.done = False
    chore.due_date = reopened
    rule.last_generated_date = reopened
    db.session.commit()
    return reopened


def tick_recurring_chore(chore: Chore, rule: RecurringChore) -> tuple:
    """Tick off the current round: the chore moves to its next date, or is done after its last one; commits.

    Returns (what the undo needs to put it back, the next due date or None when that was the last date).
    """
    before = {
        'chore_id': chore.id,
        'due_date': chore.due_date.isoformat(),
        'done': bool(chore.done),
        'rule_id': rule.id,
        'chore_timestamp': stamp(chore),
        'rule_timestamp': stamp(rule),
        'last_generated_date': rule.last_generated_date.isoformat() if rule.last_generated_date else None,
    }
    next_due = _next_occurrence(rule, chore.due_date)
    if rule.end_date and next_due > rule.end_date:
        chore.done = True
        # Past the end date, so the next page load leaves it done instead of reopening it
        rule.last_generated_date = next_due
        next_due = None
    else:
        chore.due_date = next_due
        chore.done = False
        rule.last_generated_date = next_due
    db.session.commit()
    return before, next_due


def update_chore_fields(chore: Chore, description, raw_tags) -> list:
    """Change a chore's description (when given as text) and, unless raw_tags is None, replace its tags; commits.

    Returns the chore's tags as stored.
    """
    if isinstance(description, str):
        chore.description = sanitize_text(description)
    if raw_tags is not None:
        chore.tags = json.dumps([sanitize_text(t) for t in raw_tags if isinstance(t, str)])
    db.session.commit()
    return chore_tags(chore.tags)


def chore_tags(raw) -> list:
    try:
        tg = json.loads(raw or '[]')
    except Exception:
        tg = []
    return tg


def chore_dict(i: Chore) -> dict:
    return {
        "id": i.id,
        "description": i.description,
        "done": i.done,
        "creator": i.creator,
        "timestamp": i.timestamp.isoformat(),
        "due_date": i.due_date.strftime('%Y-%m-%d') if i.due_date else None,
        "recurring_id": i.recurring_id,
        "tags": chore_tags(i.tags),
    }


def _back_from_tick():
    """Chores can be ticked off on Home and in the calendar too."""
    if came_from('main.index'):
        return back_to('main.index', 'mine', 'all', 'month', 'add')
    if came_from('main.calendar_page'):
        return back_to('main.calendar_page', 'date', 'month', 'view', 'cat', 'q', 'select')
    return back_to('main.chores', *_VIEW)


@main_bp.route('/chores/toggle/<int:chore_id>', methods=['POST'])
def toggle_chore(chore_id):
    chore = db.get_or_404(Chore, chore_id)
    # What the tapped box asked for, so a page someone else already ticked it on does not take the tick back
    wanted = request.form['done'] != '0' if 'done' in request.form else None
    if getattr(chore, 'recurring_id', None):
        rule = db.session.get(RecurringChore, getattr(chore, 'recurring_id', None))
        if rule and chore.due_date:
            today = date.today()
            ticked = recurring_chore_ticked(chore, rule, today)
            if wanted is not None and wanted == ticked:
                return _back_from_tick()
            if ticked:
                # Already ticked: a second tap takes the tick back instead of skipping another date
                reopened = reopen_recurring_chore(chore, rule, today)
                if reopened is None:
                    flash(_('This recurring chore has ended.'), 'info')
                    return _back_from_tick()
                flash(_('%(chore)s is open again. Due: %(date)s.', chore=plain(chore.description), date=day_name(reopened)), 'info')
                return _back_from_tick()
            # Ticking a recurring chore moves it to its next date, so offer a way back
            before, next_due = tick_recurring_chore(chore, rule)
            if next_due is None:
                message = _('%(chore)s done. That was its last date.', chore=plain(chore.description))
            else:
                message = _('%(chore)s done. Next due: %(date)s.', chore=plain(chore.description), date=day_name(next_due))
            offer_undo('chore_done', before, message)
            return _back_from_tick()
    done = not chore.done if wanted is None else wanted
    if done != bool(chore.done):
        chore.done = done
        db.session.commit()
        if done and (came_from('main.index') or came_from('main.calendar_page')):
            # On Home and in the calendar the chore is gone once ticked, so offer a way back there
            offer_undo('chore_ticked', {'id': chore.id, 'timestamp': stamp(chore)},
                       _('%(chore)s done.', chore=plain(chore.description)))
    return _back_from_tick()


@restorer('chore_ticked')
def _restore_chore_ticked(payload: dict) -> None:
    chore = db.session.get(Chore, payload['id'])
    if chore is not None and stamp(chore) == payload['timestamp']:
        chore.done = False


@main_bp.route('/chores/delete/<int:chore_id>', methods=['POST'])
def delete_chore(chore_id):
    chore = db.get_or_404(Chore, chore_id)
    user = sanitize_text(request.form.get('user', ''))
    if getattr(chore, 'recurring_id', None):
        rule = db.session.get(RecurringChore, getattr(chore, 'recurring_id', None))
        rule_creator = (rule.creator if rule else chore.creator) or ''
        if can_modify(user, rule_creator):
            if rule:
                trash_chore_rule(rule, user, _('Recurring chore %(chore)s moved to the trash.', chore=plain(rule.description)))
            else:
                trash_chore(chore, user, _('%(chore)s moved to the trash.', chore=plain(chore.description)))
        else:
            flash(_('Not allowed to delete recurring rule.'), 'error')
        return back_to('main.chores', *_VIEW)
    if can_modify(user, chore.creator):
        trash_chore(chore, user, _('%(chore)s moved to the trash.', chore=plain(chore.description)))
    else:
        flash(_('Not allowed to delete chore.'), 'error')
    return back_to('main.chores', *_VIEW)


@main_bp.route('/api/chores/<int:chore_id>/tags', methods=['POST'])
def update_chore_tags(chore_id):
    chore = db.get_or_404(Chore, chore_id)
    try:
        data = request.get_json(force=True) or {}
        user = sanitize_text(str(data.get('user', '')))
        if not can_modify(user, chore.creator or ''):
            return jsonify({"ok": False, "error": "not allowed"}), 403
        tags = data.get('tags', [])
        if not isinstance(tags, list):
            tags = []
        cleaned = []
        for t in tags:
            if isinstance(t, str):
                cleaned.append(sanitize_text(t))
        chore.tags = json.dumps(cleaned)
        db.session.commit()
        return jsonify({"ok": True, "id": chore.id, "tags": cleaned})
    except Exception:
        return json_error_response('Could not update tags for chore %s', chore_id)


@main_bp.route('/api/chores', methods=['GET'])
def api_get_chores():
    _ensure_current_recurring_chores(date.today())
    tags = request.args.get('tags')
    items = Chore.query.order_by(Chore.done.asc(), Chore.due_date.desc(), Chore.timestamp.desc()).all()
    if tags:
        try:
            sel = json.loads(tags)
            if isinstance(sel, list) and sel:
                def match(item_tags):
                    try:
                        arr = json.loads(item_tags or '[]')
                    except Exception:
                        arr = []
                    return any(t in arr for t in sel)
                items = [i for i in items if match(i.tags)]
        except Exception:
            pass
    return jsonify([chore_dict(i) for i in items])


@main_bp.route('/api/chores/<int:chore_id>', methods=['PUT'])
def api_update_chore(chore_id):
    chore = db.get_or_404(Chore, chore_id)
    try:
        data = request.get_json(force=True) or {}
        user = sanitize_text(str(data.get('user', '')))
        if not can_modify(user, chore.creator or ''):
            return jsonify({"ok": False, "error": "not allowed"}), 403
        desc = data.get('description')
        raw_tags = data.get('tags', [])
        tags = update_chore_fields(chore, desc, raw_tags if isinstance(raw_tags, list) else [])
        return jsonify({"ok": True, "item": {"id": chore.id, "description": chore.description, "tags": tags}})
    except Exception:
        return json_error_response('Could not update chore %s', chore_id)

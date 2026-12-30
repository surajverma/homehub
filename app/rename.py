"""Rename a family member or the admin, in the settings and wherever HomeHub recorded who did something.

Only fields that hold a person's name change, and only when the whole field is that name: who added a record, who
paid, who shares an expense, whose status it is, who deleted something. What people typed never changes, tags
included. A backup is made first, and all of it is one transaction, so a rename happens completely or not at all.

A new column that holds a person's name belongs in ``NAME_COLUMNS`` (or ``SPLIT_COLUMNS``); tests/test_rename.py
fails until every text column is listed there or named in the test as something else.
"""
import json
import logging

from flask import current_app, flash, jsonify, make_response, redirect, request, url_for
from flask_babel import gettext as _

from . import backup, db, settings
from .models import (PDF, ApiActivity, ApiToken, Chore, ExpenseBudget, ExpenseEntry, ExpiryItem, File, GroceryHistory,
                     HomeStatus, Media, MemberStatus, Note, Notice, QRCode, Recipe, RecurringChore, RecurringExpense,
                     RecurringReminder, Reminder, ShoppingItem, ShortURL, UndoStash)
from .pages import plain
from .recurrence import generation_lock
from .security import sanitize_text
from .settings_form import FormError, member_name, new_admin_name
from .undo import purge_expired

log = logging.getLogger(__name__)

# In the saved settings: {earlier name: name now}, so a browser that remembers the earlier one carries on
RENAMED_KEY = 'renamed'

NAME_COLUMNS = {
    **{model: ('creator',) for model in (Note, File, Media, PDF, ShoppingItem, GroceryHistory, Chore, RecurringChore,
                                         Recipe, ExpiryItem, ShortURL, QRCode, Reminder, RecurringReminder,
                                         RecurringExpense)},
    ExpenseEntry: ('payer', 'created_by'),
    ExpenseBudget: ('member', 'updated_by'),
    Notice: ('updated_by',),
    HomeStatus: ('name',),
    MemberStatus: ('name',),
    ApiActivity: ('acting_as',),
    UndoStash: ('owner', 'deleted_by'),
}
# Who shares an expense, as JSON (models.parse_split)
SPLIT_COLUMNS = {ExpenseEntry: ('split_with',), RecurringExpense: ('split_with',)}
# The same fields in the copies of records that the trash and Undo keep. A field called "name" is a person's only in
# a copy of a status; in a copy of an expiry item it is what the item is called.
_COPIED_FIELDS = {'creator', 'payer', 'created_by', 'updated_by', 'member'}
# How the trash writes who deleted something through the API: "Priya (via Hermes)"
_VIA = ' (via '
# Fields of a web request that say who does something, or whom it is for
_REQUEST_FIELDS = ('user', 'creator', 'payer', 'member', 'split_with', 'from_member', 'to_member')


# --- Finding and changing names. ``swap`` gets every name and answers with the one to write. ---

def _in_split(raw, swap):
    """A stored split with its names swapped; the order and the weights stay."""
    try:
        split = json.loads(raw or '')
    except ValueError:
        return raw
    if isinstance(split, list):
        changed = [swap(name) if isinstance(name, str) else name for name in split]
    elif isinstance(split, dict) and isinstance(split.get('weights'), dict):
        changed = {**split, 'weights': {swap(name): weight for name, weight in split['weights'].items()}}
    else:
        return raw
    return raw if changed == split else json.dumps(changed)


def _in_copy(value, swap, fields):
    """What the trash or an Undo keeps of a record, with its names swapped."""
    if isinstance(value, list):
        return [_in_copy(item, swap, fields) for item in value]
    if not isinstance(value, dict):
        return value
    found = {}
    for key, item in value.items():
        if key == 'split_with' and isinstance(item, str):
            item = _in_split(item, swap)
        elif key in fields and isinstance(item, str):
            item = swap(item)
        else:
            item = _in_copy(item, swap, fields)
        found[key] = item
    return found


def _in_payload(kind: str, payload: str, swap) -> str:
    before = json.loads(payload)
    after = _in_copy(before, swap, _COPIED_FIELDS | {'name'} if kind == 'status' else _COPIED_FIELDS)
    return payload if after == before else json.dumps(after)


def _swap_deleted_by(name: str, swap) -> str:
    person, via, token = name.partition(_VIA)
    return swap(person) + via + token


def names_on_records() -> set:
    """Every name that is on a record, in the trash or in the API's activity, also of people who are gone."""
    found = set()

    def note(name):
        found.add(name)
        return name
    for model, columns in NAME_COLUMNS.items():
        for column in columns:
            for name in db.session.execute(db.select(getattr(model, column)).distinct()).scalars():
                _swap_deleted_by(name or '', note)
    for model, columns in SPLIT_COLUMNS.items():
        for column in columns:
            for raw in db.session.execute(db.select(getattr(model, column)).distinct()).scalars():
                _in_split(raw, note)
    for kind, payload in db.session.execute(db.select(UndoStash.kind, UndoStash.payload)):
        _in_payload(kind, payload, note)
    return found - {''}


def _update(model, where, **values) -> None:
    """Change these columns and nothing else: a rename is no edit, so "updated at" keeps its time."""
    table = model.__table__
    kept = {column.name: column for column in table.columns if column.onupdate is not None}
    db.session.execute(db.update(table).where(where).values(**kept, **values))


def _rename_on_records(old: str, new: str) -> None:
    # A name from config.yml can hold a &, which a record has as &amp;
    written = {old, sanitize_text(old)}

    def swap(name):
        return new if name in written else name
    for model, columns in NAME_COLUMNS.items():
        for column in columns:
            _update(model, model.__table__.c[column].in_(written), **{column: new})
    for model, columns in SPLIT_COLUMNS.items():
        for column in columns:
            for raw in db.session.execute(db.select(getattr(model, column)).distinct()).scalars().all():
                changed = _in_split(raw, swap)
                if changed != raw:
                    _update(model, model.__table__.c[column] == raw, **{column: changed})
    stashes = db.session.execute(db.select(UndoStash.id, UndoStash.kind, UndoStash.payload, UndoStash.deleted_by)).all()
    for stash_id, kind, payload, deleted_by in stashes:
        _update(UndoStash, UndoStash.__table__.c.id == stash_id, payload=_in_payload(kind, payload, swap),
                deleted_by=None if deleted_by is None else _swap_deleted_by(deleted_by, swap))


# --- The rename ---

def _refuse_taken(old: str, new: str) -> None:
    """Two people under one name could never be told apart again, so a name must be free, not only among today's
    family. The same name with other capitals counts as the same, unless that is what is being changed."""
    taken = names_on_records() | set(db.session.execute(db.select(ApiToken.name)).scalars())
    if any(name.casefold() == new.casefold() for name in taken - {old, sanitize_text(old)}):
        raise FormError(_('"%(name)s" is already on something that is saved, so the two could not be told apart. Choose another name.', name=new))


def _new_name(config: dict, old: str, typed) -> str:
    """The checked new name of ``old``, who is a family member or the admin."""
    admin_name, family = config['admin_name'], config['family_members']
    # In a config.yml the admin can be one of the family members as well; then both change
    settings_with_it = [key for key, there in (('admin_name', old == admin_name), ('family_members', old in family)) if there]
    if not settings_with_it:
        raise FormError(_('That person is no longer in the list.'))
    if any(key in config['from_file'] for key in settings_with_it):
        raise FormError(_('This name is set in config.yml. Move your settings to HomeHub first, then you can rename people here.'))
    others = [name for name in family if name != old]
    new = new_admin_name(typed, others) if old == admin_name else member_name(typed, admin_name)
    if new.casefold() in {name.casefold() for name in others}:
        raise FormError(_('"%(name)s" is already a family member. Choose another name.', name=new))
    if new == old:
        raise FormError(_('That is already the name.'))
    return new


def _back_up() -> None:
    if backup.jobs.running() or backup.jobs.needs_restart:
        raise FormError(_('A backup or restore is in progress. Try again when it is done.'))
    try:
        path = backup.create_backup(parts=['database'], kind='safety')
        backup.prune_safety_backups(spare=path)
    except (backup.BackupError, OSError):
        log.exception('No backup could be made before a rename')
        raise FormError(_('HomeHub could not make a backup first, so nothing was changed. Check the free disk space.')) from None


def rename_person(old: str, typed) -> str:
    """Give a family member or the admin another name; returns it. Raises FormError, with nothing changed."""
    config = current_app.config['HOMEHUB_CONFIG']
    new = _new_name(config, old, typed)
    _refuse_taken(old, new)
    _back_up()

    def edit(values):
        if old == config['admin_name']:
            values['admin_name'] = new
        if old in config['family_members']:
            entries = values.get('family_members') or list(config['family_members'])
            values['family_members'] = [_renamed_entry(entry, old, new) for entry in entries]
        earlier = {name: new if now == old else now for name, now in _earlier_names(values).items()}
        values[RENAMED_KEY] = {name: now for name, now in {**earlier, old: new}.items() if name != new}

    def records():
        purge_expired()
        # Once more, now that nobody else can write until this is done
        _refuse_taken(old, new)
        _rename_on_records(old, new)
    # Recurring items are made under the same lock, so none is made for the old name half way
    with generation_lock:
        settings.change(edit, records)
    log.info('A person was renamed; a safety backup from just before is in data/backups')
    return new


def _renamed_entry(entry, old: str, new: str):
    if isinstance(entry, dict):
        return {**entry, 'name': new} if str(entry.get('name') or '').strip() == old else entry
    return new if str(entry).strip() == old else entry


# --- Browsers that still know the earlier name ---

def _earlier_names(values: dict) -> dict:
    renamed = values.get(RENAMED_KEY)
    return renamed if isinstance(renamed, dict) else {}


def forget_reused(values: dict) -> None:
    """Someone new may take a name that was given up; from then on it is theirs and leads to nobody else."""
    earlier = _earlier_names(values)
    if earlier:
        used = {str(entry.get('name') if isinstance(entry, dict) else entry).casefold()
                for entry in [*(values.get('family_members') or []), values.get('admin_name')]}
        values[RENAMED_KEY] = {name: now for name, now in earlier.items() if name.casefold() not in used}


def earlier_names(config: dict) -> dict:
    """{earlier name: name now} for the people who are in the household today."""
    people = {config['admin_name'], *config['family_members']}
    return {name: now for name, now in _earlier_names(config).items() if now in people and name not in people}


def stale_page_response():
    """A page that was open during a rename still sends the earlier name, which would bring it back on new records.
    Such a change is not made; the page is loaded again and then knows the new name. None for everything else."""
    if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE'):
        return None
    earlier = earlier_names(current_app.config['HOMEHUB_CONFIG'])
    if not earlier:
        return None
    body = request.get_json(silent=True) if request.is_json else None
    sent = [body.get(field) for field in _REQUEST_FIELDS] if isinstance(body, dict) else [
        value for field in _REQUEST_FIELDS for value in request.form.getlist(field)]
    old = next((name for name in sent if isinstance(name, str) and name in earlier), None)
    if old is None:
        return None
    message = _('%(old)s is called %(new)s now. The page was out of date, so nothing was saved. Please do it again.',
                old=plain(old), new=plain(earlier[old]))
    if request.headers.get('HX-Request') == 'true':
        flash(message, 'info')
        response = make_response('', 200)
        response.headers['HX-Refresh'] = 'true'
        return response
    if request.is_json or request.path.startswith('/api/'):
        return jsonify({'ok': False, 'error': message}), 409
    flash(message, 'info')
    return redirect(url_for('main.index'))

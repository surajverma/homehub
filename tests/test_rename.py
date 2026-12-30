"""Renaming a family member or the admin: every field that holds a name changes, and nothing else does."""
import json
import re
from datetime import date, datetime

import pytest

from app import backup, db, rename, settings, undo
from app.blueprints.expenses import _compute_balances
from app.models import (ApiToken, Chore, ExpenseBudget, ExpenseEntry, ExpiryItem, HomeStatus, Note, RecurringExpense,
                        ShoppingItem, UndoStash)
from tests.test_settings import SETUP, Install

# Text columns that hold something else than a person's name. A new text column belongs either here or in
# rename.NAME_COLUMNS / rename.SPLIT_COLUMNS: decide which when this test fails.
NOT_A_PERSON = {
    'note': {'content'},
    'file': {'filename', 'stored_name'},
    'media': {'title', 'url', 'filepath', 'status', 'progress'},
    'pdf': {'filename', 'compressed_path'},
    'shopping_item': {'item', 'tags'},
    'grocery_history': {'item'},
    'home_status': {'status'},
    'chore': {'description', 'tags'},
    'recurring_chore': {'description', 'tags', 'unit'},
    'recipe': {'title', 'link', 'ingredients', 'instructions', 'tags'},
    'expiry_item': {'name'},
    'short_url': {'original_url', 'short_code'},
    'qr_code': {'text', 'filename', 'original_input'},
    'notice': {'content'},
    'reminder': {'time', 'start_time', 'end_time', 'title', 'description', 'category', 'color'},
    'member_status': {'text'},
    'recurring_expense': {'uid', 'previous_uid', 'title', 'frequency', 'category', 'monthly_mode'},
    'recurring_reminder': {'title', 'description', 'frequency', 'monthly_mode', 'unit', 'time', 'category', 'color'},
    'expense_entry': {'title', 'category'},
    'expense_budget': {'category'},
    'undo_stash': {'token', 'kind', 'payload', 'module', 'label'},
    'api_token': {'name', 'token_hash', 'prefix', 'permissions', 'delete_scope'},
    'api_activity': {'token_name', 'action', 'target'},
}
# What the trash and Undo can keep, and that test_the_trash_follows (or the comment) covers
KNOWN_COPIES = {
    'note', 'shopping_item', 'recipe', 'expiry_item', 'chore', 'reminder', 'expense_entry',  # {'row': record}
    'chore_rule', 'expense_rule', 'reminder_rule',  # {'rule': record, 'chores'/'entries': [records]}
    'expense_import', 'expense_categories', 'notice', 'status',
    'chore_done', 'chore_ticked', 'reminder_done', 'trash_batch',  # ids, dates and tokens only
}


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An install with the family Priya and Dad, whose backups stay in the test's own folder."""
    install = Install(tmp_path, monkeypatch)
    real = backup.paths
    monkeypatch.setattr(backup, 'paths', lambda base_dir=None: {**real(str(tmp_path)), 'db': str(tmp_path / 'app.db')})
    install.start().client.post('/setup', data=SETUP)
    install.browser = install.as_admin()
    return install


def give_name(home, old, new, user='Administrator', client=None, **headers):
    return (client or home.browser).post('/admin/settings/rename', headers=headers,
                                         data={'user': user, 'rename': old, 'name': new})


def add(home, *rows):
    with home.app.app_context():
        db.session.add_all(rows)
        db.session.commit()


def backups(home):
    return [b for b in backup.list_backups() if b['kind'] == 'safety']


def text_columns(model):
    return {c.name for c in model.__table__.columns if isinstance(c.type, (db.String, db.Text))}


def models():
    return [mapper.class_ for mapper in db.Model.registry.mappers]


# --- Every field ---

def test_every_text_column_is_a_name_or_known_to_be_something_else():
    for model in models():
        names = {*rename.NAME_COLUMNS.get(model, ()), *rename.SPLIT_COLUMNS.get(model, ())}
        other = NOT_A_PERSON.get(model.__tablename__, set())
        assert not names & other, model
        assert names | other == text_columns(model), f'{model.__name__}: is the new column a name? See the top of this file'


def test_every_kind_of_copy_in_the_trash_is_known(home):
    assert set(undo._restorers) == KNOWN_COPIES, 'Does the new kind hold names? Check it in app/rename.py and add it here'


def full_row(model):
    """A record with Dad in every text column."""
    values = {}
    for column in model.__table__.columns:
        if column.name == 'id':
            continue
        kind = column.type.python_type
        if column.name in rename.SPLIT_COLUMNS.get(model, ()):
            values[column.name] = json.dumps({'mode': 'shares', 'weights': {'Priya': 1.0, 'Dad': 2.0}})
        elif column.name == 'payload':
            values[column.name] = json.dumps({'row': {'content': 'Dad', 'creator': 'Dad'}})
        elif column.name == 'permissions':
            values[column.name] = '{}'
        else:
            values[column.name] = {str: 'Dad', datetime: datetime(2099, 1, 2, 3, 4), date: date(2099, 1, 2),
                                   bool: False, int: 1, float: 1.0}[kind]
    if model is ApiToken:
        values['name'] = 'Hermes'
    return model(**values)


def everything():
    return {model.__tablename__: [dict(row._mapping) for row in db.session.execute(db.select(model.__table__))]
            for model in models()}


def test_a_rename_changes_the_name_in_every_field_and_nothing_else(home):
    add(home, *(full_row(model) for model in models()))
    with home.app.app_context():
        before = everything()
    assert give_name(home, 'Dad', 'Papa').status_code == 302
    with home.app.app_context():
        after = everything()
        assert 'Dad' not in rename.names_on_records() and 'Papa' in rename.names_on_records()
    for model in models():
        table = model.__tablename__
        assert len(before[table]) == len(after[table]) == 1, table
        old, new = before[table][0], after[table][0]
        for column, value in old.items():
            if column in rename.NAME_COLUMNS.get(model, ()):
                assert (value, new[column]) == ('Dad', 'Papa'), (table, column)
            elif column in rename.SPLIT_COLUMNS.get(model, ()):
                assert json.loads(new[column]) == {'mode': 'shares', 'weights': {'Priya': 1.0, 'Papa': 2.0}}
            elif column == 'payload':
                assert json.loads(new[column]) == {'row': {'content': 'Dad', 'creator': 'Papa'}}
            else:
                # Typed text, tags and times, "updated at" among them
                assert new[column] == value, (table, column)


def test_only_a_whole_name_counts(home):
    add(home, Note(content='<p>Mix it like Dad does</p>', creator='Dad'), Note(content='x', creator='Daddy'),
        Note(content='x', creator='dad'), ShoppingItem(item='Dad', creator='Priya', tags='["Dad"]'))
    give_name(home, 'Dad', 'Papa')
    with home.app.app_context():
        assert [(n.content, n.creator) for n in Note.query.order_by(Note.id)] == [
            ('<p>Mix it like Dad does</p>', 'Papa'), ('x', 'Daddy'), ('x', 'dad')]
        item = ShoppingItem.query.one()
        assert (item.item, item.creator, item.tags) == ('Dad', 'Priya', '["Dad"]')


def test_balances_are_the_same_before_and_after(home):
    day = date(2026, 12, 1)
    splits = ['["Dad", "Priya", "Administrator"]', '{"mode": "percent", "weights": {"Dad": 70, "Priya": 30}}',
              '{"mode": "amount", "weights": {"Priya": 3.33, "Dad": 6.67}}', '["Priya"]', None]
    add(home, *(ExpenseEntry(date=day, title='x', amount=10.01 + n, payer=payer, split_with=split)
                for n, split in enumerate(splits) for payer in ('Dad', 'Priya', 'Administrator')),
        ExpenseEntry(date=day, title='Settled', amount=4, payer='Dad', split_with='["Priya"]', is_settlement=True))
    with home.app.app_context():
        before = _compute_balances()['net']
    give_name(home, 'Dad', 'Papa')
    with home.app.app_context():
        after = _compute_balances()['net']
    assert before['Dad'] and after == {'Papa' if name == 'Dad' else name: money for name, money in before.items()}


# --- The trash and Undo ---

def test_the_trash_follows(home):
    client = home.browser
    day = date(2099, 1, 1)
    add(home, Note(content='Mine', creator='Dad'), ExpiryItem(name='Dad', creator='Dad', expiry_date=day),
        Chore(description='Ask Dad', creator='Dad', tags='["Dad"]'), HomeStatus(name='Dad', status='Home'),
        RecurringExpense(title='Milk', creator='Dad', unit_price=2, split_with='["Dad", "Priya"]', start_date=day),
        ExpenseEntry(title='Lunch', payer='Dad', created_by='Priya', amount=9, date=day, split_with='["Dad", "Priya"]'))
    with home.app.app_context():
        from app.blueprints import chores, expenses, expiry, notes
        with home.app.test_request_context():
            # As app/api/core.py writes who deleted something with "by"
            notes.trash_note(Note.query.one(), 'Dad (via Hermes)')
            expiry.trash_expiry_item(ExpiryItem.query.one(), 'Dad')
            chores.trash_chore(Chore.query.one(), 'Priya')
            expenses._trash_expense_rule(RecurringExpense.query.one(), True, 'Dad')
            expenses.trash_expense_entry(ExpenseEntry.query.filter_by(title='Lunch').one(), 'Dad')
    client.post('/whoishome', data={'name': 'Dad', 'action': 'clear'})
    give_name(home, 'Dad', 'Papa')
    with home.app.app_context():
        assert {s.owner for s in UndoStash.query if s.module and s.module != 'expenses'} == {'Papa'}
        assert UndoStash.query.filter_by(kind='note').one().deleted_by == 'Papa (via Hermes)'
        assert 'Dad' not in rename.names_on_records()
        for stash in UndoStash.query.all():
            undo.restore_stash(stash)
        db.session.commit()
        assert Note.query.one().creator == HomeStatus.query.one().name == 'Papa'
        item, chore = ExpiryItem.query.one(), Chore.query.one()
        assert (item.name, item.creator) == ('Dad', 'Papa')
        assert (chore.description, chore.creator, chore.tags) == ('Ask Dad', 'Papa', '["Dad"]')
        rule, entry = RecurringExpense.query.one(), ExpenseEntry.query.filter_by(title='Lunch').one()
        assert (rule.creator, rule.split_with) == ('Papa', '["Papa", "Priya"]')
        assert (entry.payer, entry.created_by, entry.split_with) == ('Papa', 'Priya', '["Papa", "Priya"]')


# --- The settings, and who may be called what ---

def test_a_member_keeps_their_place_and_colour(home):
    home.save('family', home.browser, member_name=['Priya', 'Dad', 'Mom'], member_color=['', 'teal', ''])
    give_name(home, 'Dad', 'Papa')
    assert home.saved()['family_members'] == ['Priya', {'name': 'Papa', 'color': 'teal'}, 'Mom']
    assert set(home.config()['member_colors']) == {'Papa'}


def test_the_admin_can_be_renamed(home):
    add(home, Note(content='x', creator='Administrator'), Note(content='y', creator='admin'))
    resp = give_name(home, 'Administrator', 'Boss')
    assert resp.location == '/admin/settings?user=Boss#household'
    assert home.config()['admin_name'] == 'Boss'
    with home.app.app_context():
        assert [n.creator for n in Note.query.order_by(Note.id)] == ['Boss', 'admin']
    resp = give_name(home, 'Boss', 'Chief', user='Boss', **{'HX-Request': 'true', 'HX-Request-Type': 'partial'})
    assert resp.headers['HX-Redirect'] == '/admin/settings?user=Chief#household'


def test_an_admin_who_is_also_a_family_member_changes_in_both_places(home):
    with home.app.app_context():
        settings.change(lambda values: values.update(admin_name='Dad'))
    give_name(home, 'Dad', 'Papa', user='Dad')
    assert home.config()['admin_name'] == 'Papa' and home.config()['family_members'] == ['Priya', 'Papa']


def test_a_change_of_capitals_is_a_rename_too(home):
    add(home, Note(content='x', creator='Dad'))
    give_name(home, 'Dad', 'DAD')
    assert home.config()['family_members'] == ['Priya', 'DAD']
    with home.app.app_context():
        assert Note.query.one().creator == 'DAD'


@pytest.mark.parametrize('new, says', [
    ('', 'Type the new name'), ('Dad', 'already the name'), ('priya', 'already a family member'),
    ('Administrator', 'name of the admin'), ('ADMIN', 'name of the admin'), ('<b>P</b>', 'cannot contain'),
    ('x' * 41, 'too long'), ('Grandma', 'already on something'), ('grandpa', 'already on something'),
    ('Uncle', 'already on something'), ('hermes', 'already on something'),
])
def test_a_name_that_cannot_be_used_changes_nothing(home, new, says):
    """Also a name of somebody who left: on a record, only in a split, only in the trash; or of an API token."""
    add(home, Note(content='x', creator='Dad'), Note(content='x', creator='Grandma'),
        ExpenseEntry(date=date(2026, 1, 1), title='x', payer='Dad', amount=1, split_with='["Grandpa"]'),
        UndoStash(token='t', kind='note', payload='{"row": {"creator": "Uncle"}}', expires_at=datetime(2099, 1, 1)),
        ApiToken(name='Hermes', token_hash='h', prefix='p'))
    resp = give_name(home, 'Dad', new)
    assert resp.status_code == 200 and says in resp.text and 'id="renameForm"' in resp.text
    assert home.config()['family_members'] == ['Priya', 'Dad'] and not backups(home)
    with home.app.app_context():
        assert Note.query.filter_by(creator='Dad').count() == 1


def test_someone_who_is_not_in_the_list_cannot_be_renamed(home):
    add(home, Note(content='x', creator='Grandma'))
    assert 'no longer in the list' in give_name(home, 'Grandma', 'Nani').text
    with home.app.app_context():
        assert Note.query.one().creator == 'Grandma'


def test_names_in_config_yml_are_not_renamed(home):
    home.write(family_members=['Priya', 'Dad'], feature_toggles={'notes': True})
    page = home.page(home.browser)
    assert 'move your settings to HomeHub first' in page and 'rename=Dad' not in page
    assert 'rename=Administrator' in page
    assert 'set in config.yml' in give_name(home, 'Dad', 'Papa').text
    assert home.config()['family_members'] == ['Priya', 'Dad']


def test_a_saved_name_cannot_be_typed_over(home):
    page = home.page(home.browser)
    assert re.search(r'name="member_name" value="Dad"[^>]* readonly', page)
    assert 'name="admin_name"' not in page
    home.save('household', home.browser, instance_name='Home', language='en', admin_name='Someone')
    assert home.config()['admin_name'] == 'Administrator'


def test_a_name_is_changed_in_its_own_row(home):
    """The page stays the same around it: one field opens, and the list can still be saved without losing anybody."""
    page = home.browser.get('/admin/settings?user=Administrator&rename=Dad').text
    fields = re.findall(r'<input type="text" form="renameForm" name="name"[^>]* value="([^"]*)"', page)
    assert fields == ['Dad'] and page.count('id="renameForm"') == 1
    assert re.search(r'name="member_name" value="Priya"[^>]* readonly', page)
    assert '<input type="hidden" name="member_name" value="Dad"><input type="hidden" name="member_color"' in page
    assert re.search(r'<a href="/admin/settings\?user=Administrator"[^>]*data-cancel-rename', page)
    home.save('family', home.browser, member_name=['Priya', 'Dad'], member_color=['', ''])
    assert home.config()['family_members'] == ['Priya', 'Dad']


def test_a_refused_name_stays_in_the_field_with_the_reason_under_the_list(home):
    page = give_name(home, 'Dad', '"><script>x</script>').text
    assert 'value="&#34;&gt;&lt;script&gt;x&lt;/script&gt;"' in page and '<script>x' not in page
    assert re.search(r'<p class="rename-note is-late" id="renameNote" role="alert">[^<]*cannot contain', page)


def test_the_page_stays_where_it_was_after_a_member_is_renamed(home):
    resp = give_name(home, 'Dad', 'Papa', **{'HX-Request': 'true', 'HX-Request-Type': 'partial'})
    assert resp.headers['HX-Refresh'] == 'true'


# --- All or nothing, with a backup ---

def test_a_backup_from_before_is_kept(home):
    add(home, Note(content='x', creator='Dad'))
    give_name(home, 'Dad', 'Papa')
    assert len(backups(home)) == 1


@pytest.mark.parametrize('broken', ['_rename_on_records', '_renamed_entry'])
def test_a_rename_that_fails_half_way_changes_nothing(home, monkeypatch, broken):
    add(home, Note(content='x', creator='Dad'), ExpenseBudget(member='Dad', amount=5))
    real = getattr(rename, broken)

    def fail(*args):
        real(*args)
        raise RuntimeError('the power went out')
    monkeypatch.setattr(rename, broken, fail)
    home.app.config['PROPAGATE_EXCEPTIONS'] = False
    assert give_name(home, 'Dad', 'Papa').status_code == 500
    assert home.config()['family_members'] == ['Priya', 'Dad']
    with home.app.app_context():
        assert Note.query.one().creator == ExpenseBudget.query.one().member == 'Dad'
    monkeypatch.setattr(rename, broken, real)
    assert give_name(home, 'Dad', 'Papa').status_code == 302


def test_without_a_backup_nothing_changes(home, monkeypatch):
    def full(**_kwargs):
        raise backup.BackupError('Not enough free disk space', 'no_space')
    monkeypatch.setattr(backup, 'create_backup', full)
    assert 'could not make a backup' in give_name(home, 'Dad', 'Papa').text
    assert home.config()['family_members'] == ['Priya', 'Dad']


# --- Who may ---

def test_only_the_unlocked_admin_can_rename(home):
    stranger = home.app.test_client()
    for user in ('Administrator', 'Dad', ''):
        give_name(home, 'Dad', 'Papa', user=user, client=stranger)
    give_name(home, 'Dad', 'Papa', user='Dad')
    assert give_name(home, 'Dad', 'Papa', **{'Sec-Fetch-Site': 'cross-site'}).status_code == 403
    home.browser.get('/admin/settings?user=Administrator&rename=Dad&name=Papa')
    assert home.config()['family_members'] == ['Priya', 'Dad']


# --- Browsers that know the earlier name ---

def earlier(home):
    return json.loads(re.search(r'earlierNames = (\{.*?\});', home.client.get('/').text).group(1))


def test_browsers_learn_the_new_name(home):
    assert earlier(home) == {}
    give_name(home, 'Dad', 'Papa')
    give_name(home, 'Papa', 'Pops')
    assert earlier(home) == {'Dad': 'Pops', 'Papa': 'Pops'}
    give_name(home, 'Pops', 'Dad')
    assert earlier(home) == {'Papa': 'Dad', 'Pops': 'Dad'}


def test_a_name_that_someone_new_takes_leads_to_nobody_else(home):
    give_name(home, 'Dad', 'Papa')
    home.save('family', home.browser, member_name=['Priya', 'Papa', 'Dad'])
    assert earlier(home) == {}
    home.save('family', home.browser, member_name=['Priya', 'Papa'])
    assert earlier(home) == {}


def test_a_page_from_before_the_rename_saves_nothing_under_the_earlier_name(home):
    give_name(home, 'Dad', 'Papa')
    note = {'content': 'New', 'creator': 'Dad'}
    plain = home.client.post('/notes', data=note)
    assert plain.status_code == 302 and 'Dad is called Papa now' in home.client.get('/').text
    assert home.client.post('/notes', data=note, headers={'HX-Request': 'true'}).headers['HX-Refresh'] == 'true'
    assert home.client.post('/api/reminders', json={'title': 'x', 'date': '2026-12-30', 'creator': 'Dad'}).status_code == 409
    with home.app.app_context():
        assert Note.query.count() == 0
    home.client.post('/notes', data={'content': 'Dad', 'creator': 'Papa'})
    with home.app.app_context():
        assert Note.query.one().creator == 'Papa'


@pytest.mark.parametrize('pays,gets', [('Priya', 'Dad'), ('Dad', 'Priya')])
def test_a_settlement_from_before_the_rename_is_not_recorded(home, pays, gets):
    """Priya's page still names Dad, although Priya, who sends it, was not renamed."""
    add(home, ExpenseEntry(date=date(2026, 12, 1), title='Dinner', amount=100, payer='Dad', split_with='["Priya", "Dad"]'))
    give_name(home, 'Dad', 'Papa')
    with home.app.app_context():
        before = _compute_balances()
    settle = {'user': 'Priya', 'from_member': pays, 'to_member': gets, 'amount': '50'}
    assert home.client.post('/expenses/settle', data=settle).status_code == 302
    assert 'Dad is called Papa now' in home.client.get('/').text
    with home.app.app_context():
        assert ExpenseEntry.query.count() == 1 and _compute_balances() == before
    home.client.post('/expenses/settle', data={**settle, 'from_member': 'Priya', 'to_member': 'Papa'})
    with home.app.app_context():
        assert ExpenseEntry.query.filter_by(is_settlement=True).one().split_with == '["Papa"]'

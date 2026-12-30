from datetime import date, timedelta

import pytest

from app import create_app, db
from app.blueprints.expenses import _build_month_payload, _load_expense_settings, _store_setting
from app.models import ExpenseBudget, ExpenseEntry, RecurringExpense, UndoStash


def make_app():
    test_config = {
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite://',
        'HOMEHUB_CONFIG': {
            'admin_name': 'Administrator',
            'family_members': ['Alice', 'Bob'],
        },
        'WTF_CSRF_ENABLED': False,
        'SECRET_KEY': 'test',
    }
    app = create_app(test_config)
    with app.app_context():
        db.create_all()
        db.session.execute(db.text("CREATE TABLE IF NOT EXISTS app_setting (key TEXT PRIMARY KEY, value TEXT)"))
        db.session.commit()
    return app


@pytest.fixture()
def client():
    app = make_app()
    return app.test_client()


def test_expense_settings_defaults_include_fraction_factor(client):
    with client.application.app_context():
        settings = _load_expense_settings()
    assert settings['currency'] == '₹'
    assert settings['categories'] == []
    assert settings['fraction_factor'] == 100
    assert settings['fraction_precision'] == 2


def test_expense_settings_load_fraction_factor(client):
    with client.application.app_context():
        db.session.execute(db.text("INSERT INTO app_setting(key, value) VALUES('currency', 'USD')"))
        db.session.execute(db.text("INSERT INTO app_setting(key, value) VALUES('categories', 'Groceries, Utilities')"))
        db.session.execute(db.text("INSERT INTO app_setting(key, value) VALUES('fraction_factor', '1000')"))
        db.session.commit()
        settings = _load_expense_settings()
    assert settings['currency'] == 'USD'
    assert settings['categories'] == ['Groceries', 'Utilities']
    assert settings['fraction_factor'] == 1000
    assert settings['fraction_precision'] == 3


def test_month_payload_only_includes_days_with_entries(client):
    with client.application.app_context():
        db.session.add_all([
            ExpenseEntry(date=date(2026, 5, 2), title='Milk', category='Food', unit_price=2.5, quantity=2, amount=5.0, payer='Alice'),
            ExpenseEntry(date=date(2026, 5, 18), title='Soap', category='Home', unit_price=4.0, quantity=1, amount=4.0, payer='Bob'),
        ])
        db.session.commit()

        payload = _build_month_payload(2026, 5)

    assert sorted(payload['by_date'].keys()) == ['2026-05-02', '2026-05-18']
    assert all(payload['by_date'][key]['entries'] for key in payload['by_date'])
    assert payload['settings']['fraction_factor'] == 100


def test_recurring_edit_apply_from_keeps_history(client):
    with client.application.app_context():
        rule = RecurringExpense(
            title='Milk',
            category='Food',
            unit_price=10.0,
            default_quantity=4.0,
            frequency='daily',
            monthly_mode='day_of_month',
            start_date=date(2026, 5, 1),
            end_date=date(2026, 8, 31),
            last_generated_date=date(2026, 6, 4),
            creator='Alice',
        )
        db.session.add(rule)
        db.session.flush()
        db.session.add_all([
            ExpenseEntry(date=date(2026, 6, 2), title='Milk', category='Food', unit_price=10.0, quantity=4.0, amount=40.0, payer='Alice', recurring_id=rule.id),
            ExpenseEntry(date=date(2026, 6, 3), title='Milk', category='Food', unit_price=10.0, quantity=4.0, amount=40.0, payer='Alice', recurring_id=rule.id),
            ExpenseEntry(date=date(2026, 6, 4), title='Milk', category='Food', unit_price=10.0, quantity=4.0, amount=40.0, payer='Alice', recurring_id=rule.id),
        ])
        db.session.commit()
        rid = rule.id

    with client.session_transaction() as sess:
        sess['authed'] = True

    client.post(
        f'/expenses/recurring/edit/{rid}',
        data={
            'user': 'Alice',
            'title': 'Milk',
            'category': 'Food',
            'unit_price': '10',
            'default_quantity': '3',
            'frequency': 'daily',
            'monthly_mode': 'day_of_month',
            'start_date': '2026-05-01',
            'end_date': '2026-08-31',
            'edit_strategy': 'apply_from',
            'effective_from': '2026-06-03',
        },
    )

    with client.application.app_context():
        before = ExpenseEntry.query.filter_by(recurring_id=rid, date=date(2026, 6, 2)).first()
        on_or_after = ExpenseEntry.query.filter_by(recurring_id=rid, date=date(2026, 6, 3)).first()
        rule = db.session.get(RecurringExpense, rid)

    assert before is not None
    assert before.quantity == 4.0
    assert on_or_after is not None
    assert on_or_after.quantity == 3.0
    assert rule.effective_from == date(2026, 6, 3)


def test_recurring_edit_split_rule_preserves_old_history(client):
    with client.application.app_context():
        rule = RecurringExpense(
            title='Newspaper',
            category='Home',
            unit_price=5.0,
            default_quantity=1.0,
            frequency='daily',
            monthly_mode='day_of_month',
            start_date=date(2026, 5, 1),
            end_date=None,
            last_generated_date=date(2026, 6, 4),
            creator='Alice',
        )
        db.session.add(rule)
        db.session.flush()
        db.session.add_all([
            ExpenseEntry(date=date(2026, 6, 2), title='Newspaper', category='Home', unit_price=5.0, quantity=1.0, amount=5.0, payer='Alice', recurring_id=rule.id),
            ExpenseEntry(date=date(2026, 6, 4), title='Newspaper', category='Home', unit_price=5.0, quantity=1.0, amount=5.0, payer='Alice', recurring_id=rule.id),
        ])
        db.session.commit()
        rid = rule.id

    with client.session_transaction() as sess:
        sess['authed'] = True

    client.post(
        f'/expenses/recurring/edit/{rid}',
        data={
            'user': 'Alice',
            'title': 'Newspaper',
            'category': 'Home',
            'unit_price': '6',
            'default_quantity': '1',
            'frequency': 'daily',
            'monthly_mode': 'day_of_month',
            'start_date': '2026-06-03',
            'end_date': '',
            'edit_strategy': 'split_rule',
            'effective_from': '2026-06-03',
        },
    )

    with client.application.app_context():
        old_rule = db.session.get(RecurringExpense, rid)
        new_rules = RecurringExpense.query.filter(RecurringExpense.id != rid, RecurringExpense.title == 'Newspaper').all()
        old_future = ExpenseEntry.query.filter_by(recurring_id=rid, date=date(2026, 6, 4)).first()

    assert old_rule.end_date == date(2026, 6, 2)
    assert len(new_rules) == 1
    assert new_rules[0].start_date == date(2026, 6, 3)
    assert old_future is None


def test_recurring_delete_checked_removes_generated_entries(client):
    with client.application.app_context():
        rule = RecurringExpense(
            title='Milk',
            category='Food',
            unit_price=10.0,
            default_quantity=2.0,
            frequency='daily',
            monthly_mode='day_of_month',
            start_date=date(2026, 5, 1),
            end_date=None,
            creator='Alice',
        )
        db.session.add(rule)
        db.session.flush()
        db.session.add(
            ExpenseEntry(
                date=date(2026, 5, 10),
                title='Milk',
                category='Food',
                unit_price=10.0,
                quantity=2.0,
                amount=20.0,
                payer='Alice',
                recurring_id=rule.id,
            )
        )
        db.session.commit()
        rid = rule.id

    with client.session_transaction() as sess:
        sess['authed'] = True

    client.post(f'/expenses/recurring/delete/{rid}', data={'user': 'Alice', 'delete_entries': '1'})

    with client.application.app_context():
        deleted_rule = db.session.get(RecurringExpense, rid)
        linked_entry = ExpenseEntry.query.filter_by(recurring_id=rid).first()

    assert deleted_rule is None
    assert linked_entry is None


def test_recurring_delete_unchecked_keeps_generated_entries(client):
    with client.application.app_context():
        rule = RecurringExpense(
            title='Bread',
            category='Food',
            unit_price=5.0,
            default_quantity=1.0,
            frequency='daily',
            monthly_mode='day_of_month',
            start_date=date(2026, 5, 1),
            end_date=None,
            creator='Alice',
        )
        db.session.add(rule)
        db.session.flush()
        db.session.add(
            ExpenseEntry(
                date=date(2026, 5, 10),
                title='Bread',
                category='Food',
                unit_price=5.0,
                quantity=1.0,
                amount=5.0,
                payer='Alice',
                recurring_id=rule.id,
            )
        )
        db.session.commit()
        rid = rule.id

    with client.session_transaction() as sess:
        sess['authed'] = True

    client.post(f'/expenses/recurring/delete/{rid}', data={'user': 'Alice'})

    with client.application.app_context():
        deleted_rule = db.session.get(RecurringExpense, rid)
        kept_entries = ExpenseEntry.query.all()

    assert deleted_rule is None
    assert kept_entries
    # Kept as plain history, no longer tied to the deleted rule's id (which SQLite may hand to a new rule)
    assert all(e.recurring_id is None for e in kept_entries)


def test_split_rule_at_start_falls_back_to_apply_from(client):
    with client.application.app_context():
        rule = RecurringExpense(
            title='Water',
            category='Home',
            unit_price=3.0,
            default_quantity=1.0,
            frequency='daily',
            monthly_mode='day_of_month',
            start_date=date(2026, 5, 1),
            end_date=None,
            last_generated_date=date(2026, 5, 2),
            creator='Alice',
        )
        db.session.add(rule)
        db.session.flush()
        db.session.add_all([
            ExpenseEntry(date=date(2026, 5, 1), title='Water', category='Home', unit_price=3.0, quantity=1.0, amount=3.0, payer='Alice', recurring_id=rule.id),
            ExpenseEntry(date=date(2026, 5, 2), title='Water', category='Home', unit_price=3.0, quantity=1.0, amount=3.0, payer='Alice', recurring_id=rule.id),
        ])
        db.session.commit()
        rid = rule.id

    with client.session_transaction() as sess:
        sess['authed'] = True

    client.post(
        f'/expenses/recurring/edit/{rid}',
        data={
            'user': 'Alice',
            'title': 'Water',
            'category': 'Home',
            'unit_price': '4',
            'default_quantity': '2',
            'frequency': 'daily',
            'monthly_mode': 'day_of_month',
            'start_date': '2026-05-01',
            'end_date': '',
            'edit_strategy': 'split_rule',
            'effective_from': '2026-05-01',
        },
    )

    with client.application.app_context():
        rules = RecurringExpense.query.filter_by(title='Water').all()
        original = db.session.get(RecurringExpense, rid)

    assert len(rules) == 1
    assert original is not None
    assert original.start_date == date(2026, 5, 1)
    assert original.end_date is None


def test_apply_from_effective_date_clamped_to_start_date(client):
    with client.application.app_context():
        rule = RecurringExpense(
            title='Gas',
            category='Home',
            unit_price=8.0,
            default_quantity=1.0,
            frequency='daily',
            monthly_mode='day_of_month',
            start_date=date(2026, 5, 10),
            end_date=date(2026, 5, 31),
            creator='Alice',
        )
        db.session.add(rule)
        db.session.commit()
        rid = rule.id

    with client.session_transaction() as sess:
        sess['authed'] = True

    client.post(
        f'/expenses/recurring/edit/{rid}',
        data={
            'user': 'Alice',
            'title': 'Gas',
            'category': 'Home',
            'unit_price': '8',
            'default_quantity': '2',
            'frequency': 'daily',
            'monthly_mode': 'day_of_month',
            'start_date': '2026-05-10',
            'end_date': '2026-05-31',
            'edit_strategy': 'apply_from',
            'effective_from': '2026-05-01',
        },
    )

    with client.application.app_context():
        updated = db.session.get(RecurringExpense, rid)

    assert updated.effective_from == date(2026, 5, 10)


def test_apply_from_effective_date_clamped_to_end_date(client):
    with client.application.app_context():
        rule = RecurringExpense(
            title='Phone',
            category='Utilities',
            unit_price=30.0,
            default_quantity=1.0,
            frequency='daily',
            monthly_mode='day_of_month',
            start_date=date(2026, 5, 1),
            end_date=date(2026, 5, 20),
            creator='Alice',
        )
        db.session.add(rule)
        db.session.commit()
        rid = rule.id

    with client.session_transaction() as sess:
        sess['authed'] = True

    client.post(
        f'/expenses/recurring/edit/{rid}',
        data={
            'user': 'Alice',
            'title': 'Phone',
            'category': 'Utilities',
            'unit_price': '30',
            'default_quantity': '1',
            'frequency': 'daily',
            'monthly_mode': 'day_of_month',
            'start_date': '2026-05-01',
            'end_date': '2026-05-20',
            'edit_strategy': 'apply_from',
            'effective_from': '2026-05-31',
        },
    )

    with client.application.app_context():
        updated = db.session.get(RecurringExpense, rid)

    assert updated.effective_from == date(2026, 5, 20)


# --- The last date of a recurring expense, and categories ---

TODAY = date.today()


def ended_rule(client, **extra):
    """A daily rule from 20 to 10 days ago, with its entries."""
    with client.application.app_context():
        rule = RecurringExpense(**{'title': 'Milk', 'category': 'Milk', 'unit_price': 45.0, 'default_quantity': 6.0,
                                   'frequency': 'daily', 'start_date': TODAY - timedelta(days=20),
                                   'end_date': TODAY - timedelta(days=10), 'creator': 'Alice', **extra})
        db.session.add(rule)
        db.session.commit()
        rid = rule.id
    client.get('/expenses/recurring')
    return rid


def edit(client, rid, path='', **fields):
    return client.post(f'/expenses/recurring/edit/{rid}{path}', data={
        'user': 'Alice', 'title': 'Milk', 'category': 'Milk', 'unit_price': '45', 'default_quantity': '6',
        'frequency': 'daily', 'start_date': (TODAY - timedelta(days=20)).isoformat(), 'end_date': '',
        'edit_strategy': 'apply_from', 'effective_from': (TODAY - timedelta(days=10)).isoformat(), **fields})


def days(client):
    """How many days ago each entry was."""
    client.get('/expenses')
    with client.application.app_context():
        return sorted((TODAY - e.date).days for e in ExpenseEntry.query.all())


@pytest.mark.parametrize('strategy', ['apply_from', 'split_rule', 'rewrite_all'])
def test_removing_the_last_date_lets_a_rule_run_on(client, strategy):
    rid = ended_rule(client)
    assert days(client) == list(range(10, 21))
    assert edit(client, rid, '/preview', edit_strategy=strategy).get_json()['added'] == 10
    edit(client, rid, edit_strategy=strategy)
    assert days(client) == list(range(21))
    with client.application.app_context():
        assert RecurringExpense.query.order_by(RecurringExpense.id.desc()).first().end_date is None


def test_a_rule_can_run_on_from_a_day_after_it_ended(client):
    edit(client, ended_rule(client), effective_from=(TODAY - timedelta(days=3)).isoformat())
    assert days(client) == [0, 1, 2, 3, *range(10, 21)]


def test_an_edit_without_the_last_date_field_keeps_it(client):
    rid = ended_rule(client)
    client.post(f'/expenses/recurring/edit/{rid}', data={'user': 'Alice', 'unit_price': '50'})
    with client.application.app_context():
        assert db.session.get(RecurringExpense, rid).end_date == TODAY - timedelta(days=10)


def test_a_rule_cut_short_by_a_rewrite_leaves_no_gap_when_it_runs_on(client):
    rid = ended_rule(client, end_date=None)
    assert days(client) == list(range(21))
    edit(client, rid, edit_strategy='rewrite_all', end_date=(TODAY - timedelta(days=10)).isoformat())
    assert days(client) == list(range(10, 21))
    edit(client, rid, edit_strategy='rewrite_all')
    assert days(client) == list(range(21))


def settings_of(client):
    with client.application.app_context():
        return _load_expense_settings()


def set_settings(client, **values):
    with client.application.app_context():
        for key, value in values.items():
            _store_setting(key, value)
        db.session.commit()


def add_entries(client, *categories, **extra):
    with client.application.app_context():
        db.session.add_all([ExpenseEntry(**{'date': TODAY, 'title': 'x', 'amount': 1, 'payer': 'Alice', 'category': name, **extra})
                            for name in categories])
        db.session.commit()


def categories_in_use(client):
    with client.application.app_context():
        return sorted(e.category or '' for e in ExpenseEntry.query.all())


def test_a_typed_category_is_offered_from_then_on(client):
    set_settings(client, categories='Utilities, Groceries')
    entry = {'form_type': 'single', 'user': 'Alice', 'payer': 'Alice', 'title': 'x', 'amount': '5'}
    client.post('/expenses', data={**entry, 'category': 'Leisure'})
    client.post('/expenses', data={**entry, 'category': 'groceries'})  # the spelling that is there already
    client.post('/expenses', data={**entry, 'category': 'LEISURE'})
    client.post('/expenses', data={'form_type': 'recurring', 'creator': 'Alice', 'title': 'Vet', 'unit_price': '5', 'category': 'Pets & vet'})
    assert settings_of(client)['added_categories'] == ['Leisure', 'Pets &amp; vet']
    assert set(categories_in_use(client)) == {'Groceries', 'Leisure'}
    for page in ('/expenses?add=1', '/?add=expense', '/expenses/recurring?add=1'):
        html = client.get(page).text
        assert '<option value="Leisure">' in html and '<option value="Pets &amp; vet">' in html, page
    assert 'name="budget_category" value="Leisure"' in client.get('/expenses/recurring?tab=general-settings').text


def test_a_removed_category_stays_removed_when_its_expense_is_edited(client):
    add_entries(client, 'Treats', created_by='Alice')
    set_settings(client, added_categories='["Treats", "Fun"]')
    client.post('/expenses/categories/remove', data={'user': 'Bob', 'name': 'Treats'})
    assert settings_of(client)['added_categories'] == ['Treats', 'Fun']  # admin only
    client.post('/expenses/categories/remove', data={'user': 'Administrator', 'name': 'Treats'})
    assert settings_of(client)['added_categories'] == ['Fun'] and categories_in_use(client) == ['Treats']
    with client.application.app_context():
        eid = ExpenseEntry.query.one().id
    client.post('/expenses', data={'user': 'Alice', 'id': eid, 'title': 'x', 'amount': '7', 'category': 'Treats'})
    assert settings_of(client)['added_categories'] == ['Fun'] and categories_in_use(client) == ['Treats']
    html = client.get('/expenses/recurring?tab=general-settings').text
    assert 'Treats' in html[html.index('id="otherCategories"'):]


def test_a_category_from_the_settings_has_no_cross(client):
    set_settings(client, categories='Groceries', added_categories='["Fun"]')
    client.post('/expenses/categories/remove', data={'user': 'Administrator', 'name': 'Groceries'})
    assert settings_of(client)['categories'] == ['Groceries']
    html = client.get('/expenses/recurring?tab=general-settings').text
    assert html.count('Stop offering Fun') == 1 and 'Stop offering Groceries' not in html


def undo(client):
    with client.application.app_context():
        token = UndoStash.query.order_by(UndoStash.id.desc()).first().token
    assert client.post(f'/undo/{token}').get_json()['ok']


def budgets_of(client):
    with client.application.app_context():
        return {b.category: b.amount for b in ExpenseBudget.query.all()}


def rename(client, old, new, user='Administrator', path=''):
    return client.post('/expenses/categories/rename' + path, data={'user': user, 'from': old, 'to': new})


def test_renaming_a_category_changes_everything_that_uses_it(client):
    set_settings(client, categories='Grocery, Rent', added_categories='["Fun"]')
    add_entries(client, 'Grocery', 'Grocery', 'Rent', None)
    with client.application.app_context():
        db.session.add_all([RecurringExpense(title='Milk', unit_price=1, creator='Alice', category='Grocery', start_date=TODAY + timedelta(days=9)),
                            ExpenseBudget(category='Grocery', amount=500)])
        db.session.commit()
    assert rename(client, 'Grocery', 'Food', user='Alice', path='/preview').status_code == 403
    rename(client, 'Grocery', 'Food', user='Alice')
    assert 'Food' not in categories_in_use(client)
    preview = rename(client, 'Grocery', 'Food & drink', path='/preview').get_json()
    assert preview['ok'] and preview['title'] == 'Rename "Grocery" to "Food & drink"?' and preview['summary'].startswith('2 expenses')
    assert len(preview['details']) == 2 and 'Grocery' in categories_in_use(client)
    rename(client, 'Grocery', 'Food & drink')
    name = 'Food &amp; drink'
    assert categories_in_use(client) == ['', name, name, 'Rent'] and budgets_of(client) == {name: 500}
    assert settings_of(client)['categories'] == [name, 'Rent'] and settings_of(client)['added_categories'] == ['Fun']
    with client.application.app_context():
        assert RecurringExpense.query.one().category == name
    undo(client)
    assert categories_in_use(client) == ['', 'Grocery', 'Grocery', 'Rent'] and budgets_of(client) == {'Grocery': 500}
    assert settings_of(client)['categories'] == ['Grocery', 'Rent']
    with client.application.app_context():
        assert RecurringExpense.query.one().category == 'Grocery'


def test_renaming_onto_another_category_merges_the_two(client):
    set_settings(client, categories='Groceries', added_categories='["Grocery", "Fun"]')
    add_entries(client, 'Grocery', 'Groceries', 'grocery')
    with client.application.app_context():
        db.session.add_all([ExpenseBudget(category='Grocery', amount=5), ExpenseBudget(category='Groceries', amount=500)])
        db.session.commit()
    preview = rename(client, 'Grocery', 'groceries', path='/preview').get_json()
    assert preview['title'] == 'Merge "Grocery" into "Groceries"?' and preview['confirm'] == 'Merge'
    rename(client, 'Grocery', 'groceries')
    assert categories_in_use(client) == ['Groceries', 'Groceries', 'grocery'] and budgets_of(client) == {'Groceries': 500}
    assert settings_of(client)['categories'] == ['Groceries'] and settings_of(client)['added_categories'] == ['Fun']
    undo(client)
    assert categories_in_use(client) == ['Groceries', 'Grocery', 'grocery'] and budgets_of(client) == {'Grocery': 5, 'Groceries': 500}
    assert settings_of(client)['added_categories'] == ['Grocery', 'Fun']


def spend(client, category):
    client.post('/expenses', data={'user': 'Alice', 'title': 'x', 'amount': '7', 'date': TODAY.isoformat(), 'category': category})


def lists_of(client):
    settings = settings_of(client)
    return settings['categories'], settings['added_categories']


def test_undoing_a_category_rename_keeps_what_others_did_since(client):
    set_settings(client, categories='Rent, Food, Bills', added_categories='["Fun"]')
    add_entries(client, 'Food')
    rename(client, 'Food', 'Groceries')
    spend(client, 'Travel')
    undo(client)
    assert lists_of(client) == (['Rent', 'Food', 'Bills'], ['Fun', 'Travel'])
    assert categories_in_use(client) == ['Food', 'Travel']
    # An expense that got the new name in between keeps it, and it stays on offer
    rename(client, 'Food', 'Groceries')
    spend(client, 'Groceries')
    undo(client)
    assert lists_of(client) == (['Rent', 'Food', 'Bills'], ['Fun', 'Travel', 'Groceries'])
    assert categories_in_use(client) == ['Food', 'Groceries', 'Travel']


def test_undoing_a_merge_or_a_removal_keeps_what_others_added_since(client):
    set_settings(client, categories='Food', added_categories='["Groceries", "Fun"]')
    add_entries(client, 'Food', 'Groceries')
    rename(client, 'Food', 'Groceries')
    assert lists_of(client) == (['Groceries'], ['Fun'])
    spend(client, 'Travel')
    undo(client)
    assert lists_of(client) == (['Food'], ['Groceries', 'Fun', 'Travel'])
    assert categories_in_use(client) == ['Food', 'Groceries', 'Travel']
    client.post('/expenses/categories/remove', data={'user': 'Administrator', 'name': 'Fun'})
    spend(client, 'Pets')
    undo(client)
    assert lists_of(client) == (['Food'], ['Groceries', 'Fun', 'Travel', 'Pets'])


def test_undoing_a_category_rename_leaves_a_later_budget_alone(client):
    set_settings(client, categories='Food')
    with client.application.app_context():
        db.session.add(ExpenseBudget(category='Food', amount=500))
        db.session.commit()
    rename(client, 'Food', 'Groceries')
    with client.application.app_context():
        ExpenseBudget.query.delete()
        db.session.commit()
    undo(client)
    assert budgets_of(client) == {}


@pytest.mark.parametrize('old,new', [('Nope', 'x'), ('Fun', ''), ('Fun', 'a, b'), ('Fun', 'x' * 65), ('Fun', 'Fun'), ('', 'x')])
def test_a_rename_that_makes_no_sense_is_refused(client, old, new):
    set_settings(client, added_categories='["Fun"]')
    add_entries(client, 'Fun', None)
    assert rename(client, old, new, path='/preview').status_code == 400
    rename(client, old, new)
    assert categories_in_use(client) == ['', 'Fun'] and settings_of(client)['added_categories'] == ['Fun']


def test_a_skipped_day_is_struck_through(client):
    with client.application.app_context():
        db.session.add(ExpenseEntry(date=TODAY, title='Milk', amount=270, unit_price=45, quantity=6, skipped=True))
        db.session.commit()
    assert client.get('/expenses').text.count('class="amount is-done"') == 2  # in its day and in the month

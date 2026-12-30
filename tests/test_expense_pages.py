"""The Expenses page and the recurring expenses page as they are shown (app/expense_view.py)."""
import re
from datetime import date, timedelta

import pytest

from api_support import Home
from app import expense_view
from app.models import ExpenseEntry, RecurringExpense, db

RUPEES = {'currency': '₹', 'fraction_precision': 2}
OCT = date(2026, 10, 1)


@pytest.fixture
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


def add(home, day=OCT, title='Milk', amount=10.0, payer='Mom', **fields):
    with home.ctx():
        entry = ExpenseEntry(date=day, title=title, amount=amount, payer=payer, **fields)
        db.session.add(entry)
        db.session.commit()
        return entry.id


def october(home, more=''):
    return home.client.get('/expenses?y=2026&m=10' + more).text


@pytest.mark.parametrize('value,currency,text', [
    (850, '₹', '₹850'), (3300, '₹', '₹3.3k'), (3000, '₹', '₹3k'), (120_000, '₹', '₹1.2L'), (25_000_000, '₹', '₹2.5Cr'),
    (120_000, '$', '$120k'), (2_500_000, '$', '$2.5M'), (0, '$', '$0')])
def test_short_money(value, currency, text):
    assert expense_view.short_money(value, {'currency': currency}) == text


def test_equal_days_in_a_row_are_one_line(home):
    with home.ctx():
        rule = RecurringExpense(title='Paper', unit_price=5, default_quantity=1, frequency='daily', creator='Mom')
        db.session.add(rule)
        db.session.flush()
        for i, price in enumerate([5, 5, 5, 6]):
            db.session.add(ExpenseEntry(date=OCT + timedelta(days=i), title='Paper', unit_price=price, quantity=1, amount=price,
                                        payer='Mom', recurring_id=rule.id))
        db.session.add(ExpenseEntry(date=OCT + timedelta(days=5), title='Paper', unit_price=6, quantity=1, amount=6, payer='Mom',
                                    recurring_id=rule.id, skipped=True))
        db.session.commit()
    add(home, title='Settlement', is_settlement=True)
    with home.app.test_request_context('/'):
        from app.blueprints.expenses import _build_month_payload
        [group] = expense_view.entry_groups(_build_month_payload(2026, 10)['by_date'])
    assert group['total'] == 21 and [(len(r['entries']), r['amount'], r['skipped']) for r in group['runs']] == [(3, 15, False), (1, 6, False), (1, 6, True)]


def test_a_day_edited_on_its_own_is_a_line_of_its_own(home):
    with home.ctx():
        rule = RecurringExpense(title='Paper', unit_price=5, default_quantity=1, frequency='daily', creator='Mom')
        db.session.add(rule)
        db.session.flush()
        days = [ExpenseEntry(date=OCT + timedelta(days=i), title='Paper', unit_price=5, quantity=1, amount=5, payer='Mom', category='News',
                             recurring_id=rule.id) for i in range(5)]
        days[0].category, days[2].payer, days[4].title = 'Gifts', 'Dad', 'Sunday paper'
        db.session.add_all(days)
        db.session.commit()
        ids = [e.id for e in days]
    with home.app.test_request_context('/'):
        from app.blueprints.expenses import _build_month_payload
        [group] = expense_view.entry_groups(_build_month_payload(2026, 10)['by_date'])
    # Five days, three of them changed: the line of the whole goes by the most common labels, the total stays
    assert (group['title'], group['category'], group['payer'], group['total'], group['counted']) == ('Paper', 'News', 'Mom', 25, 5)
    assert [r['entries'] for r in group['runs']] == [[i] for i in ids]
    html = october(home)
    rows = {i: html[html.index(f'id="run-{i}"'):].split('</li>')[0] for i in ids}
    assert 'Gifts' in rows[ids[0]] and 'Gifts' not in rows[ids[1]] and 'News' not in rows[ids[1]]
    assert '</span>Dad' in rows[ids[2]] and '</span>Dad' not in rows[ids[3]] and 'Sunday paper' in rows[ids[4]]
    html = october(home, '&select=1')
    picks = {i: html[html.index(f'id="pick-{i}"'):].split('</li>')[0] for i in ids}
    assert all(f'name="ids" value="{i}"' in row for i, row in picks.items())
    assert 'Gifts' in picks[ids[0]] and '</span>Dad' in picks[ids[2]] and '</span>Mom' not in picks[ids[2]]
    assert 'Select Sunday paper' in picks[ids[4]] and 'News' in picks[ids[1]]
    # Deleting the one of Dad's leaves the others
    home.client.post('/expenses/bulk-delete', data={'user': 'Dad', 'ids': [str(ids[2])]})
    with home.ctx():
        assert [e.id for e in ExpenseEntry.query.filter(ExpenseEntry.date < OCT + timedelta(days=9))] == [i for i in ids if i != ids[2]]


def test_small_categories_fold_into_other_and_keep_their_colours(home):
    summary = {'per_category': {f'C{i}': 100.0 - i for i in range(10)}, 'uncategorised': 500.0}
    with home.app.test_request_context('/'):
        rows = expense_view.category_rows(summary, ['C1', 'C0'])
    assert len(rows) == 8 and rows[0][0] == 'Uncategorised' and rows[-1][0] == 'Other'
    assert sum(r[1] for r in rows) == pytest.approx(sum(summary['per_category'].values()) + 500)
    colours = expense_view.category_colours(['C0', 'C1', 'Zoo'], ['C1', 'C0'])
    assert (colours['C1'], colours['C0']) == ('var(--chart-1)', 'var(--chart-2)') and len(set(colours.values())) == 3


def test_page_shows_the_month_and_the_open_day(home):
    add(home, title='Milk &amp; eggs', category='Food', split_with='["Mom", "Dad"]')
    html = october(home, '&sel=2026-10-01')
    panel = html[html.index('id="dayPanel"'):]
    assert 'Milk &amp; eggs' in panel and '&amp;amp;' not in html and 'Mom ₹5, Dad ₹5' in panel
    # What each person paid is there for them alone
    assert '<div data-for-user="Mom" hidden><span class="meta">You paid</span><strong>₹10</strong>' in html
    assert 'Dad owes Mom' in html
    # Another month without a day chosen
    assert 'Pick a day' in home.client.get('/expenses?y=2020&m=2').text


@pytest.mark.parametrize('query', ['y=2026&m=13', 'y=0&m=0', 'y=99999&m=1', 'y=x&m=y', 'sel=2026-02-31', 'sel=9999-12-31', 'edit=999', 'edit=-1',
                                   'edit=99999999999999999999', 'add=1&sel=x', 'select=1'])
def test_odd_addresses_open_the_page(home, query):
    add(home)
    assert home.client.get('/expenses?' + query).status_code == 200


def test_old_link_to_the_rules(home):
    assert home.client.get('/expenses?open=recurring').location == '/expenses/recurring'


def test_a_saved_expense_opens_its_day(home):
    resp = home.client.post('/expenses', data={'title': 'Tea', 'amount': '10', 'date': '2026-10-03', 'user': 'Mom', 'payer': 'Mom'})
    assert resp.location == '/expenses?y=2026&m=10&sel=2026-10-03'
    with home.ctx():
        eid = ExpenseEntry.query.one().id
    assert f'name="id" value="{eid}"' in october(home, f'&edit={eid}')
    home.client.post('/expenses', data={'id': eid, 'title': 'Not mine', 'amount': '1', 'date': '2026-10-03', 'user': 'Dad', 'payer': 'Dad'})
    home.client.post('/expenses', data={'id': eid, 'title': 'Not mine', 'amount': '1', 'date': '2026-10-03', 'payer': 'Dad'})
    with home.ctx():
        assert ExpenseEntry.query.one().title == 'Tea'


def test_a_problem_keeps_the_split_as_typed(home):
    resp = home.client.post('/expenses', data={
        'title': 'Trip', 'amount': '100', 'date': '2026-10-03', 'payer': 'Mom', 'user': 'Mom', 'split_present': '1', 'split_mode': 'percent',
        'split_with': ['Mom', 'Dad'], 'split_weight__Mom': '70', 'split_weight__Dad': '20'})
    assert resp.status_code == 200 and 'name="split_weight__Mom" value="70"' in resp.text
    assert 'name="split_with" value="Dad" checked' in resp.text
    with home.ctx():
        assert ExpenseEntry.query.count() == 0


def test_a_run_is_deleted_as_one_and_only_your_own(home):
    ids = [add(home), add(home, OCT + timedelta(days=1)), add(home, payer='Dad')]
    home.client.post('/expenses/bulk-delete', data={'user': 'Mom', 'ids': [f'{ids[0]},{ids[1]}', ids[2], 'x,,1e9']})
    with home.ctx():
        assert [e.id for e in ExpenseEntry.query] == [ids[2]]


def test_changes_keep_the_month_that_is_open(home):
    eid = add(home)
    resp = home.client.post(f'/expenses/delete/{eid}', data={'user': 'Mom'}, headers={'Referer': 'http://localhost/expenses?y=2026&m=10&sel=2026-10-01&evil=1'})
    assert resp.location == '/expenses?y=2026&m=10&sel=2026-10-01'


def test_what_people_type_stays_text(home):
    evil = '"><img src=x onerror=alert(1)>'
    with home.ctx():
        db.session.add(RecurringExpense(title=evil, unit_price=5, default_quantity=1, frequency=evil, category=evil, creator=evil, start_date=OCT,
                                        end_date=OCT, split_with='{"mode": "shares", "weights": {"\\"><img src=x onerror=alert(1)>": 1}}'))
        db.session.commit()
    with home.ctx():
        # As an older version could have stored them
        db.session.execute(db.text('CREATE TABLE IF NOT EXISTS app_setting (key TEXT PRIMARY KEY, value TEXT)'))
        db.session.execute(db.text("INSERT INTO app_setting(key, value) VALUES ('categories', :v), ('currency', :v)"), {'v': evil})
        db.session.commit()
    add(home, title=evil, category=evil, payer=evil, created_by=evil + '2', split_with='["\\"><img src=x onerror=alert(1)>", "Mom"]')
    for path in ('/expenses?y=2026&m=10&sel=2026-10-01', '/expenses?y=2026&m=10&edit=1', '/expenses?y=2026&m=10&select=1', '/expenses?add=1',
                 '/expenses/recurring', '/expenses/recurring?edit=1', '/expenses/recurring?add=1', '/expenses/recurring?tab=general-settings'):
        resp = home.client.get(path)
        assert resp.status_code == 200 and '<img src=x' not in resp.text, path


# --- Amounts, and the list of the month's entries ---

@pytest.mark.parametrize('value,currency,text', [
    (7020, '₹', '₹7,020'), (0, '₹', '₹0'), (12.5, '₹', '₹12.50'), (1234567.891, '₹', '₹12,34,567.89'), (100000, '₹', '₹1,00,000'),
    (1234567, '$', '$1,234,567'), (-1500.5, '$', '-$1,500.50'), (99.999, '₹', '₹100'), (-0.001, '₹', '₹0'), (None, '€', '€0')])
def test_money(value, currency, text):
    assert expense_view.money(value, {'currency': currency, 'fraction_precision': 2}) == text


def entries(html):
    return html[html.index('id="entryGroups"'):html.index('class="entry-tools"')]


def test_a_recurring_expense_is_one_line_that_opens(home):
    with home.ctx():
        rule = RecurringExpense(title='Paper', unit_price=1000, frequency='daily', creator='Mom', end_date=OCT, start_date=OCT)
        db.session.add(rule)
        db.session.flush()
        db.session.add_all([ExpenseEntry(date=OCT + timedelta(days=i), title='Paper', unit_price=1000, quantity=1, amount=1000, payer='Mom',
                                         category='News', recurring_id=rule.id, skipped=i == 2) for i in range(5)])
        db.session.commit()
        rid = rule.id
    html = entries(october(home))
    head, days = html[:html.index('class="entry-days"')], html[html.index('class="entry-days"'):]
    assert 'open' not in head[head.index('<details'):head.index('<summary')] and '₹4,000' in head and '4 days, 1 skipped' in head and 'News' in head
    assert days.count('class="row"') == 3 and f'edit={rid}' in days
    # Two days together go to the trash together; a single one has its own buttons
    assert days.count('/expenses/bulk-delete') == 2 and days.count('/expenses/skip/') == 1


def test_equal_expenses_on_following_days_stay_apart(home):
    for i in range(3):
        add(home, day=OCT + timedelta(days=i), title='Coffee')
    html = entries(october(home))
    assert html.count('class="row "') == 3 and html.count('title="Edit"') == 3


def test_entries_can_be_searched_filtered_and_sorted(home):
    add(home, title='Milk &amp; eggs', category='Food', amount=5)
    add(home, title='Bus', category='Travel', amount=300, payer='Dad', day=OCT + timedelta(days=3))
    add(home, title='Apples', category='Food', amount=20, payer='Dad', day=OCT + timedelta(days=1))
    add(home, title='Gift', amount=50)

    def titles(more):
        html = entries(october(home, more))
        return sorted((t for t in ('Milk', 'Bus', 'Apples', 'Gift') if f'row-title">{t}' in html), key=lambda t: html.index(f'row-title">{t}'))
    assert titles('') == ['Apples', 'Bus', 'Gift', 'Milk']
    assert titles('&sort=amount') == ['Bus', 'Gift', 'Apples', 'Milk'] and titles('&sort=date') == ['Bus', 'Apples', 'Gift', 'Milk']
    assert titles('&q=MILK+%26') == ['Milk'] and titles('&q=food') == ['Apples', 'Milk'] and titles('&q=food+app') == ['Apples']
    assert titles('&cat=Food&who=Dad') == ['Apples'] and titles('&cat=-') == ['Gift'] and titles('&cat=Nope') == []
    html = october(home, '&cat=Food')
    assert '2 expenses found' in html and '<strong>₹25</strong>' in html and 'cat=Food' in html[html.index('id="calendar-grid"'):]
    assert '<strong>₹375</strong>' in html  # the month's own total does not change
    # A change keeps the filter
    eid = add(home, title='Old', category='Food')
    resp = home.client.post(f'/expenses/delete/{eid}', data={'user': 'Mom'}, headers={'Referer': 'http://localhost/expenses?y=2026&m=10&cat=Food&evil=1'})
    assert 'cat=Food' in resp.location and 'evil' not in resp.location
    assert '<script>' not in entries(october(home, '&q=%3Cscript%3E&cat=%3Cscript%3E&who=%22%3E%3Cscript%3E'))


def test_the_list_ends_with_the_total_of_the_month(home):
    """It is what the amounts above it add up to, so not there when only some are listed or none."""
    assert 'id="entryTotal"' not in october(home)
    for amount, fields in [(10.25, {}), (20.5, {'payer': 'Dad'}), (99, {'skipped': True}), (500, {'is_settlement': True})]:
        add(home, amount=amount, **fields)

    def total(more=''):
        found = re.search(r'id="entryTotal"><span>Total This Month</span><span class="amount">([^<]+)<', october(home, more))
        return found and found.group(1)
    assert total() == total('&sort=amount') == total('&select=1') == '₹30.75'
    assert total('&q=milk') is None and total('&who=Dad') is None and total('&q=nothing') is None

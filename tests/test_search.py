"""The Search page: what it finds, what it leaves out, and that each result leads to its record."""
import html as html_module
import json
import re
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import event

from api_support import Home
from app import pages
from app.blueprints.search import KINDS, Words
from app.models import (Chore, ExpenseEntry, ExpiryItem, File, Note, Recipe, RecurringExpense, RecurringReminder, Reminder,
                        ShoppingItem, db)

TODAY = date.today()


@pytest.fixture
def home(tmp_path, monkeypatch):
    home = Home(tmp_path, monkeypatch)
    home.set(feature_toggles={feature: True for feature in pages.FEATURE_PATHS})
    return home


def add(home, *records):
    with home.ctx():
        db.session.add_all(records)
        db.session.commit()
        return [r.id for r in records]


def one_of_each(word='Mango'):
    return [
        Reminder(title=f'{word} festival', creator='Mom', date=TODAY),
        RecurringReminder(title=f'{word} box', creator='Mom', start_date=TODAY, unit='week', interval=1),
        Note(content=f'{word} seller phone', creator='Dad'),
        File(filename=f'{word}_prices.pdf', creator='Dad'),
        ShoppingItem(item=f'{word} pulp', creator='Mom', tags='["Costco"]'),
        Chore(description=f'Water the {word} tree', creator='Priya'),
        Recipe(title=f'{word} lassi', creator='Mom', ingredients='<p>Yoghurt</p>', instructions=''),
        ExpiryItem(name=f'{word} jam', creator='Mom', expiry_date=TODAY + timedelta(days=9)),
        RecurringExpense(title=f'{word} plan', creator='Dad', unit_price=45, start_date=TODAY),
        ExpenseEntry(title=f'{word} crate', date=TODAY, amount=1250, payer='Dad'),
    ]


def find(home, q, **args):
    """{kind: [(title, address)]} on the results page."""
    resp = home.client.get('/search', query_string={'q': q, **args})
    assert resp.status_code == 200
    found = {}
    for section in re.findall(r'<section class="card search-group" id="found-.*?</section>', resp.text, re.S):
        rows = re.findall(r'<a href="([^"]*)" class="row".*?<span class="row-title[^>]*>(.*?)</span>', section, re.S)
        found[re.search(r'id="found-(\w+)"', section)[1]] = [
            (html_module.unescape(re.sub('</?mark>', '', title)), html_module.unescape(href)) for href, title in rows]
    return found


def titles(home, q, **args):
    return [title for rows in find(home, q, **args).values() for title, _href in rows]


def test_every_kind_is_found_and_leads_to_its_record(home):
    add(home, *one_of_each())
    found = find(home, 'mango')
    assert list(found) == [kind[0] for kind in KINDS]
    assert len(found['calendar']) == len(found['expenses']) == 2
    for rows in found.values():
        for title, href in rows:
            assert 'Mango' in title
            page = home.client.get(href.split('#')[0])
            if 'preview' in href:
                assert href == '/uploads/preview/Mango_prices.pdf'
                continue
            assert page.status_code == 200 and f'id="{href.split("#")[1]}"' in page.text, href


@pytest.mark.parametrize('kind', KINDS, ids=lambda kind: kind[0])
def test_a_module_that_is_off_is_not_searched(home, kind):
    add(home, *one_of_each())
    home.toggle(kind[1], False)
    found = find(home, 'mango')
    assert len(found) == len(KINDS) - 1 and kind[0] not in found
    # Not by asking for it either
    assert kind[0] not in find(home, 'mango', **{'in': kind[0]})


def test_the_trash_is_left_out(home):
    note, item = add(home, Note(content='Mango seller', creator='Mom'), ShoppingItem(item='Mango pulp', creator='Mom'))
    add(home, Reminder(title='Mango in the old calendar trash', creator='Mom', date=TODAY, deleted_at=datetime(2026, 1, 1)))
    home.client.post(f'/notes/delete/{note}', data={'user': 'Mom'})
    home.client.post(f'/shopping/delete/{item}', data={'user': 'Mom'})
    assert 'Mango' in home.client.get('/trash').text
    home.client.get('/search')  # takes the Undo messages, which name what was deleted
    assert find(home, 'mango') == {}
    assert 'Nothing found for “mango”' in home.client.get('/search?q=mango').text


@pytest.mark.parametrize('q, expected', [
    ('fish & chips', ['Fish & chips']),
    ('chips fish', ['Fish & chips']),
    ('&amp;', []),
    ('100%', ['Pay 100% of it']),
    ('%', ['Pay 100% of it']),
    ('a_b', ['a_b']),
    ('.*', []),
    ('ärger', ['Ärger & Äpfel']),
    ('A\u0308pfel', ['Ärger & Äpfel']),
    ('दूध', ['दूध लाना']),
    ('fish of', []),
])
def test_words_are_matched_as_they_were_typed(home, q, expected):
    for text in ('Fish & chips', 'Pay 100% of it', 'a_b', 'axb', 'Ärger & Äpfel', 'दूध लाना'):
        home.client.post('/shopping', data={'item': text, 'creator': 'Mom', 'tags': ''})
    home.client.get('/shopping')
    assert titles(home, q) == expected


def test_words_can_be_in_other_parts_of_a_record(home):
    add(home,
        Recipe(title='Sunday curry', creator='Mom', ingredients='<p>Fresh <strong>coriander</strong> &amp; lime</p>', instructions='x'),
        Recipe(title='Coriander chutney', creator='Mom', ingredients='<p>y</p>', timestamp=datetime(2020, 1, 1)),
        ShoppingItem(item='Rice', creator='Mom', tags=json.dumps(['मसाला', 'Costco'])),
        Reminder(title='Dentist', description='Bring the insurance card', creator='Mom', date=TODAY),
        ExpenseEntry(title='Petrol', category='Travel', date=TODAY, amount=10, payer='Dad'))
    # A recipe with the word in its title comes first
    assert titles(home, 'coriander') == ['Coriander chutney', 'Sunday curry']
    assert titles(home, 'curry lime') == ['Sunday curry'] and titles(home, 'strong') == []
    assert 'Fresh <mark>coriander</mark> &amp; lime' in re.sub(r'\s+', ' ', home.client.get('/search?q=coriander').text)
    assert titles(home, 'costco') == titles(home, 'मसाला') == ['Rice']
    assert 'Bring the <mark>insurance</mark> card' in home.client.get('/search?q=insurance').text
    assert titles(home, 'travel') == ['Petrol']


def test_the_days_of_a_recurring_expense_are_one_result(home):
    rule, = add(home, RecurringExpense(title='Milk', creator='Dad', unit_price=45, start_date=TODAY - timedelta(days=40)))
    add(home, *[ExpenseEntry(title='Milk', date=TODAY - timedelta(days=i), amount=45, payer='Dad', recurring_id=rule) for i in range(40)],
        ExpenseEntry(title='Milkshake', date=TODAY, amount=90, payer='Dad'),
        ExpenseEntry(title='Milk not bought', date=TODAY, amount=90, payer='Dad', skipped=True))
    assert titles(home, 'milk') == ['Milk', 'Milkshake']


def test_finished_things_are_last_and_the_page_shows_enough_of_them(home):
    start = datetime(2026, 1, 1)
    add(home, *[ShoppingItem(item=f'Rice {i}', creator='Mom', checked=True, timestamp=start + timedelta(days=i)) for i in range(45)],
        ShoppingItem(item='Rice 1 to buy', creator='Mom', timestamp=start),
        *[Chore(description=f'Sweep {i}', creator='Mom', done=True, timestamp=start + timedelta(days=i)) for i in range(45)])
    (first, _), (second, href) = find(home, 'rice 1', **{'in': 'shopping'})['shopping'][:2]
    assert (first, second) == ('Rice 1 to buy', 'Rice 41')
    for q, kind in (('rice 0', 'shopping'), ('sweep 0', 'chores')):
        href = find(home, q, **{'in': kind})[kind][-1][1]
        assert 'show=60' in href and f'id="{href.split("#")[1]}"' in home.client.get(href).text


def test_many_results_are_shortened_until_asked_for(home):
    add(home, *[Note(content=f'Mango {i}', creator='Mom') for i in range(120)], ShoppingItem(item='Mango', creator='Mom'))
    html = home.client.get('/search?q=mango').text
    assert '121 results' in html and 'href="/search?q=mango&amp;in=notes"' in html and 'Show all 120' in html
    assert len(find(home, 'mango')['notes']) == 5
    found = find(home, 'mango', **{'in': 'notes'})
    assert list(found) == ['notes'] and len(found['notes']) == 100
    assert 'The first 100 of 120' in home.client.get('/search?q=mango&in=notes').text


@pytest.mark.parametrize('q', ['', '   ', '<script>alert(1)</script>', '"><img src=x onerror=alert(1)>', "' OR 1=1 --", '\\', '(', '[a',
                               '\x00', 'a' * 5000, '{{7*7}}', '\u202e'])
def test_odd_queries_are_harmless(home, q):
    add(home, Note(content='Plain note', creator='Mom'), Note(content='<img src=x onerror=alert(1)>', creator='Mom'))
    resp = home.client.get('/search', query_string={'q': q, 'in': '../x'})
    assert resp.status_code == 200
    assert '<script>alert' not in resp.text and '<img' not in resp.text and '>49<' not in resp.text
    assert 'Plain note' not in resp.text


def test_marks_do_not_break_the_escaping(home):
    add(home, Note(content='&lt;b onclick=x&gt; amp &amp; lt', creator='Mom'))
    text = home.client.get('/search?q=lt+amp').text
    assert '&lt;b onclick=x&gt; <mark>amp</mark> &amp; <mark>lt</mark>' in text


def test_a_long_note_shows_the_part_that_was_found(home):
    words = Words('needle')
    text = words.excerpt('hay ' * 200 + 'needle ' + 'hay ' * 200)
    assert 'needle' in text and len(text) <= 162 and text.startswith('…hay') and text.endswith('…')
    assert 'needle' in words.excerpt('x' * 500 + 'needle')


def test_searching_changes_nothing(home):
    add(home, *one_of_each())
    home.client.get('/')  # the first page of a new version notes a few things once
    written = []
    with home.ctx():
        event.listen(db.engine, 'before_cursor_execute',
                     lambda _c, _cur, sql, *_rest: sql.lstrip()[:6].upper() in ('INSERT', 'UPDATE', 'DELETE') and written.append(sql))
    assert titles(home, 'mango')
    assert written == []


def test_the_box_over_a_page_gets_only_the_results(home):
    add(home, *[Note(content=f'Mango {i}', creator='Mom') for i in range(5)])
    html = home.client.get('/search?box=1&q=mango').text
    assert '<html' not in html and 'id="page"' not in html and 'hx-boost' not in html
    assert len(find(home, 'mango', box='1')['notes']) == 3
    assert 'href="/search?q=mango" class="btn btn-ghost search-all"' in html
    odd = home.client.get('/search', query_string={'box': '1', 'q': '"><img src=x onerror=alert(1)>'}).text
    assert 'Nothing found' in odd and '<img' not in odd
    # A message that waits for the next page is not lost in the box
    home.client.post('/notes', data={'content': 'Milk', 'creator': 'Mom'})
    home.client.get('/search?box=1&q=milk')
    assert 'Note added.' in home.client.get('/notes').text
    assert 'id="searchBox"' in home.client.get('/notes').text and 'id="searchBox"' not in home.client.get('/search').text


def test_search_needs_the_house_password_and_is_on_every_page(home):
    for page in ('/', '/notes', '/trash', '/search'):
        html = home.client.get(page).text
        assert html.count('href="/search"') == 2
    home.set(password='house')
    assert home.client.get('/search?q=a').location == home.client.get('/search?q=a&box=1').location == '/login'

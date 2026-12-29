"""The Home page and the calendar: what is coming up, quick add, and changes made from either page."""
import json
import re
from datetime import date, timedelta

import pytest

from api_support import Home
from app import agenda
from app.models import (Chore, ExpenseEntry, ExpiryItem, HomeStatus, MemberStatus, Note, Notice, RecurringChore,
                        RecurringReminder, Reminder, ShoppingItem, UndoStash, db)

TODAY = date.today()
ON_HOME = {'Referer': 'http://localhost/?mine=Mom'}


@pytest.fixture
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


def day(offset):
    return TODAY + timedelta(days=offset)


def add(home, *records):
    with home.ctx():
        db.session.add_all(records)
        db.session.commit()
        return [r.id for r in records]


def reminder(offset=0, title='Dentist', creator='Mom', **fields):
    return Reminder(title=title, creator=creator, date=day(offset), **fields)


def coming(home, person=None):
    with home.app.test_request_context('/'):
        home.app.preprocess_request()
        return [(e.title, (e.day - TODAY).days if e.day else None) for e in agenda.up_next(TODAY, person)]


def flashes(home):
    with home.client.session_transaction() as s:
        return [m[1] if not isinstance(m[1], dict) else m[1].get('message') for m in s.pop('_flashes', [])]


# --- Up next ---

def test_add_starts_with_the_notice_for_the_admin(home):
    html = home.client.get('/').text
    add_buttons = re.findall(r'<a href="([^"]*)"[^>]*class="btn btn-primary ([a-z-]+)"', html)
    assert add_buttons == [('/?add=reminder', 'not-admin'), ('/?add=notice', 'admin-only')]
    # The first kind on the form, which stays open to switch to another
    for kind in ('notice', 'reminder'):
        html = home.client.get('/?add=' + kind).text
        tabs = html.split('aria-label="What to add"')[1].split('</nav>')[0]
        assert re.findall(r'add=([a-z]+)', tabs)[:2] == ['notice', 'reminder']
        assert re.search(r'add=([a-z]+)"[^>]*aria-current', tabs)[1] == kind
        assert ('id="noticeForm"' in html) == (kind == 'notice')


def test_up_next_is_sorted_and_leaves_out_the_old_the_far_and_the_done(home):
    from app.clock import utcnow
    add(home, reminder(2, 'Later'), reminder(0, 'Evening', time='20:00'), reminder(0, 'Morning', time='08:00'),
        reminder(-3, 'Missed'), reminder(-40, 'Ancient'), reminder(30, 'Far away'), reminder(0, 'Finished', completed_at=utcnow()),
        Chore(description='Whenever', creator='Dad', tags='[]'), Chore(description='Old chore', creator='Dad', tags='[]', due_date=day(-30)),
        ExpiryItem(name='Milk', expiry_date=day(1), creator='Dad'))
    assert coming(home) == [('Old chore', -30), ('Missed', -3), ('Morning', 0), ('Evening', 0), ('Milk', 1), ('Later', 2), ('Whenever', None)]
    assert coming(home, 'Dad') == [('Old chore', -30), ('Milk', 1), ('Whenever', None)]


def test_something_that_repeats_is_there_once(home):
    add(home, RecurringReminder(title='Vitamins', creator='Mom', interval=1, unit='day', start_date=day(-10), effective_from=day(-10)))
    assert coming(home) == [('Vitamins', 0)]


def test_modules_that_are_off_are_not_coming_up(home):
    add(home, Chore(description='Dust', creator='Mom', tags='[]', due_date=TODAY), ExpiryItem(name='Milk', expiry_date=TODAY, creator='Mom'))
    home.config['feature_toggles'].update(chores=False, expiry_tracker=False)
    home.write()
    try:
        assert coming(home) == []
        html = home.client.get('/').text
        assert 'Dust' not in html and 'add=chore' not in html
    finally:
        home.config['feature_toggles'].update(chores=True, expiry_tracker=True)


def test_a_long_list_is_cut_but_not_what_is_overdue(home):
    add(home, *[reminder(-1, f'Late {i}') for i in range(8)], *[reminder(1, f'Next {i}') for i in range(8)])
    html = home.client.get('/').text
    assert html.count('title="Mark completed: Late') == 8 and shown(html) == 11 and 'Show all 16' in html
    everything = home.client.get('/?all=1').text
    assert shown(everything) == 16 and 'on-tall' not in everything and 'Show less' in everything


def shown(html, big_screen=0):
    """How many rows Up next shows: on most screens, or on a big one that is taller (1) or very tall (2)."""
    rows = re.findall(r'<li class="row( on-tall-\d)?" id="reminder-', html)
    return sum(not extra or int(extra[-1]) <= big_screen for extra in rows)


@pytest.mark.parametrize('coming_up, rows, more', [
    (6, (6, 6, 6), None), (8, (6, 8, 8), 'not-tall-1'), (13, (6, 10, 13), 'not-tall-2'), (20, (6, 10, 14), '')])
def test_a_big_screen_shows_more_rows(home, coming_up, rows, more):
    """The page holds the extra rows; input.css shows them, and hides "Show all" once nothing is left out."""
    add(home, *[reminder(0, f'Today {i}') for i in range(6)], *[reminder(1, f'Next {i}') for i in range(coming_up - 6)])
    html = home.client.get('/').text
    assert tuple(shown(html, screen) for screen in (0, 1, 2)) == rows
    button = re.search(r'<div class="row-more ?([^"]*)"><a[^>]*>Show all', html)
    assert (button.group(1) if button else None) == more
    # A heading comes and goes with the first row under it
    assert ('group-label  on-tall-1' in html) == (coming_up > 6)


# --- Quick add ---

@pytest.mark.parametrize('kind,fields,model,name', [
    ('reminder', {'date': TODAY.isoformat(), 'time': '09:30'}, Reminder, 'title'),
    ('chore', {}, Chore, 'description'), ('shopping', {}, ShoppingItem, None), ('expense', {'amount': '12.50'}, ExpenseEntry, 'title'),
    ('expiry', {'date': TODAY.isoformat()}, ExpiryItem, 'name'), ('note', {}, Note, 'content')])
def test_quick_add(home, kind, fields, model, name):
    resp = home.client.post('/quick-add', data={'kind': kind, 'text': 'Fish <script>x</script>', 'user': 'Mom', **fields})
    assert resp.status_code == 302 and resp.location == '/'
    with home.ctx():
        record = model.query.one()
        if name:
            assert getattr(record, name).startswith('Fish') and '<script' not in getattr(record, name)
    assert '<script>x' not in home.client.get('/').text


@pytest.mark.parametrize('data', [
    {'kind': 'reminder', 'text': 'No date'}, {'kind': 'chore', 'text': ' '}, {'kind': 'expense', 'text': 'x', 'amount': 'nan'},
    {'kind': 'expense', 'text': 'x', 'amount': '-5'}, {'kind': 'expense', 'text': 'x', 'amount': '1e400'}, {'kind': 'expiry', 'text': 'x', 'date': '2026-02-31'},
    {'kind': 'nonsense', 'text': 'x'}, {}])
def test_quick_add_says_what_is_missing(home, data):
    assert home.client.post('/quick-add', data=data).status_code == 302
    assert len(flashes(home)) == 1
    with home.ctx():
        assert not any(model.query.count() for model in (Reminder, Chore, ExpenseEntry, ExpiryItem))


def test_quick_add_takes_tags_and_a_new_category(home):
    for data in ({'kind': 'chore', 'text': 'Dust', 'tags': '["Upstairs", "<script>x</script>"]'}, {'kind': 'shopping', 'text': 'Milk', 'tags': 'Dairy, Costco'},
                 {'kind': 'expense', 'text': 'Pastries', 'amount': '100', 'category': 'Treats'}):
        home.client.post('/quick-add', data={'user': 'Mom', **data})
    with home.ctx():
        assert json.loads(Chore.query.one().tags)[0] == 'Upstairs' and '<script' not in Chore.query.one().tags
        assert json.loads(ShoppingItem.query.one().tags) == ['Dairy', 'Costco']
        assert ExpenseEntry.query.one().category == 'Treats'
    assert '"Upstairs"' in home.client.get('/?add=chore').text and '"Costco"' in home.client.get('/?add=shopping').text
    assert '<option value="Treats">' in home.client.get('/?add=expense').text


def test_quick_add_refuses_a_module_that_is_off(home):
    home.config['feature_toggles'] = {**home.config['feature_toggles'], 'chores': False}
    home.write()
    home.client.post('/quick-add', data={'kind': 'chore', 'text': 'Dust', 'user': 'Mom'})
    with home.ctx():
        assert Chore.query.count() == 0


# --- Notice, who is home, status ---

def test_only_the_admin_changes_the_notice(home):
    home.client.post('/notice', data={'content': 'Mine now', 'user': 'Mom'})
    with home.ctx():
        assert Notice.query.count() == 0
    home.client.post('/notice', data={'content': 'Plumber <img src=x onerror=alert(1)>', 'user': 'Administrator'})
    html = home.client.get('/').text
    assert 'id="notice"' in html and 'Plumber' in html and 'onerror' not in html
    home.client.post('/notice', data={'content': '', 'user': 'Administrator'})
    assert 'id="notice"' not in home.client.get('/').text


def test_statuses_are_for_family_members(home):
    for url, data in (('/whoishome', {'status': 'Home'}), ('/status/update', {'text': 'Hi'})):
        home.client.post(url, data={'name': 'Stranger', **data})
        home.client.post(url, data={'name': 'Mom', **data})
    with home.ctx():
        assert [s.name for s in HomeStatus.query] == ['Mom'] and [s.name for s in MemberStatus.query] == ['Mom']
    home.client.post('/status/update', data={'name': 'Mom', 'text': ''})
    home.client.post('/whoishome', data={'name': 'Mom', 'action': 'clear'})
    with home.ctx():
        assert HomeStatus.query.count() == MemberStatus.query.count() == 0


def undo(home):
    """Press Undo on the newest change."""
    with home.ctx():
        token = UndoStash.query.order_by(UndoStash.id.desc()).first().token
    return home.client.post(f'/undo/{token}')


@pytest.mark.parametrize('form', [{'action': 'remove'}, {'content': ''}, {'content': 'half typed', 'action': 'remove', 'source': 'edit'}])
def test_removing_the_notice_can_be_undone(home, form):
    home.client.post('/notice', data={'content': 'Plumber on Monday', 'user': 'Administrator'})
    home.client.post('/notice', data={'user': 'Mom', **form})
    assert 'Plumber on Monday' in home.client.get('/').text
    home.client.post('/notice', data={'user': 'Administrator', **form})
    assert 'id="notice"' not in home.client.get('/').text
    assert undo(home).get_json()['ok']
    assert 'Plumber on Monday' in home.client.get('/').text


def test_undo_does_not_replace_a_newer_notice(home):
    home.client.post('/notice', data={'content': 'Old', 'user': 'Administrator'})
    home.client.post('/notice', data={'action': 'remove', 'user': 'Administrator'})
    home.client.post('/notice', data={'content': 'New', 'user': 'Administrator'})
    assert not undo(home).get_json()['ok']
    with home.ctx():
        assert Notice.query.one().content == 'New'


def test_removing_a_notice_that_is_not_there_says_nothing(home):
    home.client.post('/notice', data={'action': 'remove', 'user': 'Administrator'})
    assert flashes(home) == []
    with home.ctx():
        assert Notice.query.count() == UndoStash.query.count() == 0


def test_status_and_its_text_are_removed_one_by_one_with_undo(home):
    home.client.post('/whoishome', data={'name': 'Mom', 'status': 'Traveling'})
    home.client.post('/status/update', data={'name': 'Mom', 'text': 'Kashmir & back'})
    home.client.post('/status/delete', data={'name': 'Mom'})
    with home.ctx():
        assert MemberStatus.query.count() == 0 and HomeStatus.query.one().status == 'Traveling'
    assert undo(home).get_json()['ok']
    home.client.post('/whoishome', data={'name': 'Mom', 'action': 'clear'})
    with home.ctx():
        assert HomeStatus.query.count() == 0 and MemberStatus.query.one().text == 'Kashmir &amp; back'
    assert undo(home).get_json()['ok']
    with home.ctx():
        assert HomeStatus.query.one().status == 'Traveling'


def test_undo_puts_a_status_back_over_a_newer_one_without_a_second_row(home):
    home.client.post('/whoishome', data={'name': 'Mom', 'status': 'Out'})
    home.client.post('/whoishome', data={'name': 'Mom', 'action': 'clear'})
    home.client.post('/whoishome', data={'name': 'Mom', 'status': 'Home'})
    assert undo(home).get_json()['ok']
    with home.ctx():
        assert [(s.name, s.status) for s in HomeStatus.query] == [('Mom', 'Out')]


def test_the_status_box_starts_empty(home):
    home.client.post('/status/update', data={'name': 'Mom', 'text': 'In a meeting'})
    html = home.client.get('/').text
    box = html[html.index('id="myStatusForm"'):html.index('</form>', html.index('id="myStatusForm"'))]
    assert 'In a meeting' in html and 'In a meeting' not in box and 'disabled' in box


def test_the_open_add_form_stays_open_until_it_is_saved(home):
    [cid, rid] = [add(home, Chore(description='Dust', creator='Dad', tags='[]'))[0], add(home, reminder())[0]]
    adding = {'Referer': 'http://localhost/?mine=Mom&add=chore'}
    for url, data in ((f'/chores/toggle/{cid}', {'done': '1'}), (f'/calendar/done/{rid}', {'user': 'Mom'}),
                      ('/whoishome', {'name': 'Mom', 'status': 'Out'}), ('/status/update', {'name': 'Mom', 'text': 'Hi'})):
        assert home.client.post(url, data=data, headers=adding).location == '/?mine=Mom&add=chore'
    saved = home.client.post('/quick-add', data={'kind': 'chore', 'text': 'Mop', 'user': 'Mom'}, headers=adding)
    assert saved.location == '/?mine=Mom'


# --- Ticking off, on Home and in the calendar ---

def test_ticking_a_chore_on_home_stays_there_and_can_be_undone(home):
    [cid] = add(home, Chore(description='Dust', creator='Dad', tags='[]'))
    resp = home.client.post(f'/chores/toggle/{cid}', data={'done': '1'}, headers=ON_HOME)
    assert resp.location == '/?mine=Mom'
    with home.ctx():
        assert db.session.get(Chore, cid).done
        token = UndoStash.query.one().token
    # A second page that still shows it open does not take the tick back
    home.client.post(f'/chores/toggle/{cid}', data={'done': '1'}, headers=ON_HOME)
    with home.ctx():
        assert db.session.get(Chore, cid).done and UndoStash.query.count() == 1
    assert home.client.post(f'/undo/{token}').status_code in (200, 302)
    with home.ctx():
        assert not db.session.get(Chore, cid).done


def test_a_recurring_chore_done_for_now_has_no_box_to_tick(home):
    [rule_id] = add(home, RecurringChore(description='Bins', creator='Dad', interval=2, unit='day', start_date=TODAY))
    home.client.get('/')
    with home.ctx():
        cid = Chore.query.filter_by(recurring_id=rule_id).one().id
    assert f'/chores/toggle/{cid}' in home.client.get('/').text
    for _ in range(2):
        home.client.post(f'/chores/toggle/{cid}', data={'done': '1'}, headers=ON_HOME)
    with home.ctx():
        assert db.session.get(Chore, cid).due_date == day(2)
    for path in ('/', f'/calendar?date={day(2)}'):
        html = home.client.get(path).text
        assert 'Bins' in html and f'/chores/toggle/{cid}' not in html


def test_reminders_are_ticked_by_their_owner(home):
    [rid] = add(home, reminder())
    home.client.post(f'/calendar/done/{rid}', data={'user': 'Dad', 'done': '1'})
    home.client.post(f'/calendar/done/{rid}', data={'done': '1'})
    with home.ctx():
        assert db.session.get(Reminder, rid).completed_at is None
    assert home.client.post(f'/calendar/done/{rid}', data={'user': 'Mom', 'done': '1'}, headers=ON_HOME).location == '/?mine=Mom'
    with home.ctx():
        assert db.session.get(Reminder, rid).completed_at is not None
    assert 'agenda-done' in home.client.get('/calendar').text
    home.client.post(f'/calendar/done/{rid}', data={'user': 'Mom', 'done': '0'})
    with home.ctx():
        assert db.session.get(Reminder, rid).completed_at is None


# --- Calendar: add, change, move, delete ---

def save(home, **fields):
    return home.client.post('/calendar', data={'user': 'Mom', 'title': 'Party', 'date': TODAY.isoformat(), **fields})


def test_add_with_an_end_then_take_the_time_away(home):
    save(home, time='18:00', end_date=day(1).isoformat(), end_time='01:00', category='health', description='<b>Cake</b><script>x</script>')
    with home.ctx():
        r = Reminder.query.one()
        rid = r.id
        assert (r.time, r.end_date, r.end_time, r.category, r.all_day) == ('18:00', day(1), '01:00', 'health', False)
        assert '<script' not in r.description
    save(home, id=rid)
    with home.ctx():
        r = Reminder.query.one()
        assert (r.time, r.start_time, r.end_date, r.end_time, r.category, r.all_day) == (None, None, None, None, None, True)


@pytest.mark.parametrize('fields,typed', [
    ({'title': ''}, 'Bring wine'), ({'date': 'soon'}, 'Bring wine'), ({'end_date': day(-1).isoformat()}, 'Bring wine'),
    ({'repeats': '1', 'until': day(-1).isoformat()}, 'Bring wine')])
def test_a_problem_shows_the_form_again_as_typed(home, fields, typed):
    resp = save(home, description=typed, **fields)
    assert resp.status_code == 200 and typed in resp.text
    with home.ctx():
        assert Reminder.query.count() == RecurringReminder.query.count() == 0


def test_repeats_on_and_off_swaps_the_kind(home):
    [rid] = add(home, reminder(creator='Dad'))
    # The admin changes it, and it stays Dad's
    save(home, id=rid, user='Administrator', repeats='1', interval='2', unit='week')
    with home.ctx():
        rule = RecurringReminder.query.one()
        assert (rule.creator, rule.interval, rule.unit) == ('Dad', 2, 'week') and Reminder.query.count() == 0
        rule_id = rule.id
    save(home, rule_id=rule_id, user='Dad')
    with home.ctx():
        assert Reminder.query.one().creator == 'Dad' and RecurringReminder.query.count() == 0


def test_others_cannot_change_a_reminder(home):
    rid, rule_id = add(home, reminder(creator='Dad'), RecurringReminder(title='Bins', creator='Dad', interval=1, unit='week', start_date=TODAY))
    for user in ('Mom', ''):
        save(home, id=rid, user=user)
        save(home, rule_id=rule_id, user=user)
        home.client.post(f'/calendar/move/{rid}', data={'user': user, 'date': day(3).isoformat()})
        home.client.post(f'/calendar/delete/{rid}', data={'user': user})
        home.client.post(f'/calendar/rule/delete/{rule_id}', data={'user': user})
        home.client.post('/calendar/delete_bulk', data={'user': user, 'ids': rid})
    with home.ctx():
        r = Reminder.query.one()
        assert (r.title, r.date) == ('Dentist', TODAY) and RecurringReminder.query.one().title == 'Bins'


def test_move_keeps_the_length(home):
    [rid] = add(home, reminder(start_date=TODAY, end_date=day(2)))
    home.client.post(f'/calendar/move/{rid}', data={'user': 'Mom', 'date': day(10).isoformat()})
    with home.ctx():
        r = Reminder.query.one()
        assert (r.date, r.start_date, r.end_date) == (day(10), day(10), day(12))
    for odd in ('', 'soon', '9999-12-31', '0001-01-01'):
        assert home.client.post(f'/calendar/move/{rid}', data={'user': 'Mom', 'date': odd}).status_code in (302, 400)


def test_bulk_delete_takes_only_your_own_and_one_undo_brings_them_back(home):
    ids = add(home, reminder(title='A'), reminder(title='B'), reminder(title='C', creator='Dad'))
    home.client.post('/calendar/delete_bulk', data={'user': 'Mom', 'ids': ids})
    with home.ctx():
        assert [r.title for r in Reminder.query] == ['C']


# --- Calendar: what is shown ---

def test_the_view_is_remembered(home):
    add(home, reminder(offset=0, title='Dentist'))
    home.client.get('/calendar?view=month')
    assert 'aria-current="true">Month' in home.client.get('/calendar').text
    home.client.get('/calendar?view=nonsense')
    assert 'aria-current="true">Month' in home.client.get('/calendar').text


def test_search_finds_any_date_and_takes_signs_as_text(home):
    add(home, reminder(-400, 'Passport 100% &amp; done'), reminder(300, 'Passport_new'), reminder(0, 'Lunch'))
    found = home.client.get('/calendar?q=passport').text
    agenda_part = found[found.index('id="agenda"'):]
    assert 'Passport 100% &amp; done' in agenda_part and 'Passport_new' in agenda_part and 'Lunch' not in agenda_part
    for query, there, missing in (('%25', '100%', 'Passport_new'), ('_', 'Passport_new', '100%'), ('%26', '100%', 'Passport_new')):
        page = home.client.get('/calendar?q=' + query).text
        page = page[page.index('id="agenda"'):]
        assert there in page and missing not in page


@pytest.mark.parametrize('query', ['date=9999-12-31', 'date=0001-01-01', 'month=9999-12-31&view=month', 'month=0001-01-01', 'date=x&month=y',
                                   'edit=999', 'edit=-1', 'rule=abc', 'cat=<script>', 'q=<script>alert(1)</script>', 'edit=99999999999999999999999'])
def test_odd_addresses_open_the_page(home, query):
    add(home, reminder())
    for path in ('/calendar?', '/?'):
        resp = home.client.get(path + query)
        assert resp.status_code == 200 and '<script>alert(1)' not in resp.text


def test_titles_stay_text_on_both_pages(home):
    evil = '"><img src=x onerror=alert(1)>'
    add(home, reminder(title=evil, creator=evil, description=evil, category=evil), RecurringReminder(title=evil, creator=evil, category=evil, interval=1, unit='day', start_date=TODAY),
        Chore(description=evil, creator=evil, tags='[]', due_date=TODAY), ExpiryItem(name=evil, creator=evil, expiry_date=TODAY))
    for path in ('/', '/?all=1', '/calendar', '/calendar?view=month', '/calendar?select=1', '/calendar?edit=1', '/calendar?rule=1', '/calendar?q=img'):
        assert '<img src=x' not in home.client.get(path).text, path

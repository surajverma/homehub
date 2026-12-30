"""A reminder's category is one of the keys in config.yml (reminders > categories), or nothing.

The tests use tests/household.yml, which has the keys health, bills and school.
"""
import pytest

from app import create_app, db
from app.models import Reminder, RecurringReminder

NOT_KEYS = ['unknown', 'health"', 'health x', '<b>health</b>', ' ', 42, ['health']]


@pytest.fixture()
def app():
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite://', 'SECRET_KEY': 'test'})
    with app.app_context():
        db.create_all()
    return app


@pytest.fixture()
def client(app):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess['authed'] = True
    return client


def create(client, **extra):
    payload = {'title': 'Dentist', 'date': '2026-11-20', 'creator': 'Alice', **extra}
    resp = client.post('/api/reminders', json=payload)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()


def stored_reminder(app, rid):
    with app.app_context():
        return db.session.get(Reminder, rid).category


def stored_rule(app, rid):
    with app.app_context():
        return db.session.get(RecurringReminder, rid).category


def test_one_off_create_keeps_a_configured_key(app, client):
    data = create(client, category='health')
    assert data['reminder']['category'] == 'health'
    assert stored_reminder(app, data['reminder']['id']) == 'health'


def test_one_off_create_trims_a_configured_key(app, client):
    data = create(client, category='  bills ')
    assert stored_reminder(app, data['reminder']['id']) == 'bills'


@pytest.mark.parametrize('value', NOT_KEYS)
def test_one_off_create_drops_other_categories(app, client, value):
    data = create(client, category=value)
    assert data['reminder']['category'] is None
    assert stored_reminder(app, data['reminder']['id']) is None


def test_recurring_create_keeps_a_configured_key(app, client):
    data = create(client, category='school', recurring={'interval': 1, 'unit': 'week'})
    assert stored_rule(app, data['recurring_id']) == 'school'


@pytest.mark.parametrize('value', NOT_KEYS)
def test_recurring_create_drops_other_categories(app, client, value):
    data = create(client, category=value, recurring={'interval': 1, 'unit': 'week'})
    assert stored_rule(app, data['recurring_id']) is None


def test_recurring_create_cleans_the_colour(app, client):
    data = create(client, color='<span>red</span>', recurring={'interval': 1, 'unit': 'week'})
    with app.app_context():
        assert db.session.get(RecurringReminder, data['recurring_id']).color == 'red'


@pytest.mark.parametrize('value', NOT_KEYS)
def test_one_off_edit_drops_other_categories(app, client, value):
    rid = create(client, category='health')['reminder']['id']
    resp = client.patch(f'/api/reminders/{rid}', json={'creator': 'Alice', 'category': value})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['reminder']['category'] is None
    assert stored_reminder(app, rid) is None


def test_one_off_edit_changes_and_clears_a_key(app, client):
    rid = create(client, category='health')['reminder']['id']
    client.patch(f'/api/reminders/{rid}', json={'creator': 'Alice', 'category': 'bills'})
    assert stored_reminder(app, rid) == 'bills'
    client.patch(f'/api/reminders/{rid}', json={'creator': 'Alice', 'category': ''})
    assert stored_reminder(app, rid) is None


def test_one_off_edit_without_category_keeps_it(app, client):
    rid = create(client, category='health')['reminder']['id']
    client.patch(f'/api/reminders/{rid}', json={'creator': 'Alice', 'title': 'Dentist at 4'})
    assert stored_reminder(app, rid) == 'health'


@pytest.mark.parametrize('value', NOT_KEYS)
def test_rule_edit_drops_other_categories(app, client, value):
    rid = create(client, category='health', recurring={'interval': 1, 'unit': 'week'})['recurring_id']
    resp = client.patch(f'/api/recurring_rules/{rid}', json={'creator': 'Alice', 'category': value})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()['rule']['category'] is None


def test_rule_edit_keeps_a_configured_key(app, client):
    rid = create(client, recurring={'interval': 1, 'unit': 'week'})['recurring_id']
    resp = client.patch(f'/api/recurring_rules/{rid}', json={'creator': 'Alice', 'category': 'bills'})
    assert resp.get_json()['rule']['category'] == 'bills'


def test_month_view_lists_only_configured_keys(app, client):
    create(client, category='health')
    create(client, category='health"')
    month = client.get('/api/reminders?scope=month&date=2026-11-20').get_json()
    assert sorted(r['category'] or '' for r in month['reminders']) == ['', 'health']

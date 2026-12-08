import hmac
import hashlib
import json
import time

from urllib.parse import parse_qsl
from flask import current_app, request, session, redirect, url_for, render_template, flash, jsonify
from ..blueprints import main_bp
from .. import admin
from .. import api
from ..config import load_config, upload_limit_bytes
from ..models import db
from werkzeug.security import check_password_hash
from flask_babel import gettext as _, ngettext
from urllib.parse import urlsplit

# Endpoints that answer without the site password. The calendar feed checks its own
# token (calendar apps can't log in) and answers 404 to anything else.
_OPEN_ENDPOINTS = (
    'main.login',
    'main.healthz',
    'main.calendar_feed',
    'main.telegram_auth',
)


_WRITE_METHODS = ('POST', 'PUT', 'PATCH', 'DELETE')


def _is_cross_site_write() -> bool:
    """True when another site made the browser send this change.

    Without a site password no cookie is needed, so a page anywhere on the internet could
    otherwise submit forms to HomeHub on the home network. Browsers say where a request
    came from in Sec-Fetch-Site; older ones only send Origin.
    """
    if request.method not in _WRITE_METHODS:
        return False
    fetch_site = request.headers.get('Sec-Fetch-Site')
    if fetch_site:
        return fetch_site not in ('same-origin', 'none')
    origin = request.headers.get('Origin')
    if not origin:
        # Scripts and tools such as curl send neither header
        return False
    return urlsplit(origin).netloc != request.host


@main_bp.before_app_request
def reload_config_and_auth():
    if _is_cross_site_write():
        current_app.logger.warning('Blocked a cross-site %s to %s', request.method, request.path)
        return _('This request came from another website and was blocked.'), 403
    try:
        current_app.config['HOMEHUB_CONFIG'] = load_config()
        current_app.config['MAX_CONTENT_LENGTH'] = upload_limit_bytes(current_app.config['HOMEHUB_CONFIG'])
    except Exception:
        pass
    cfg = current_app.config.get('HOMEHUB_CONFIG', {})
    endpoint = request.endpoint or ''
    if cfg.get('password_hash'):
        if (
            not session.get('authed')
            and not session.get('telegram_authenticated')
            and not endpoint.startswith('static')
            and endpoint not in _OPEN_ENDPOINTS
        ):
            # /api/v1 (app/api): a valid token gets through, anything else gets the API's own 401.
            # Every other page logs in as before; a token opens nothing outside /api/v1.
            if api.is_api_request():
                if not api.token_opens_gate():
                    return api.unauthorized_response()
            else:
                return redirect(url_for('main.login'))
    else:
        if endpoint == 'main.login':
            return redirect(url_for('main.index'))


@main_bp.route('/login', methods=['GET', 'POST'])
def login():
    config = current_app.config['HOMEHUB_CONFIG']
    if not config.get('password_hash'):
        return redirect(url_for('main.index'))
    # Same lockout as the admin password, counted separately for the site login
    client = 'login:' + (request.remote_addr or 'unknown')
    if request.method == 'POST':
        if admin.unlock_wait_seconds(client):
            # Still locked: the form below says so and counts down
            pass
        elif check_password_hash(config.get('password_hash'), request.form.get('password', '')):
            admin.clear_failed_attempts(client)
            session['authed'] = True
            flash(_('Logged in successfully.'), 'success')
            return redirect(url_for('main.index'))
        else:
            admin.record_failed_attempt(client)
            flash(_('Invalid password'), 'error')
    # Also on a plain reload, so the form stays disabled for as long as the server refuses attempts
    return render_template('login.html', config=config, hide_user_ui=True,
                           lockout_seconds=admin.unlock_wait_seconds(client))


@main_bp.route('/healthz')
def healthz():
    """For Docker's HEALTHCHECK: the app is up and can reach its database."""
    try:
        db.session.execute(db.text('SELECT 1'))
    except Exception:
        current_app.logger.exception('Health check could not query the database')
        return jsonify({'ok': False}), 503
    return jsonify({'ok': True})


@main_bp.route('/admin/unlock', methods=['POST'])
def admin_unlock():
    if not admin.admin_password_enabled():
        return jsonify({'ok': True, 'password_enabled': False})
    client = request.remote_addr or 'unknown'
    wait = admin.unlock_wait_seconds(client)
    if wait:
        return jsonify({'ok': False, 'error': ngettext('Too many attempts. Try again in %(num)s second.', 'Too many attempts. Try again in %(num)s seconds.', wait)}), 429
    payload = request.get_json(silent=True) or {}
    if admin.try_unlock(str(payload.get('password', '')), client):
        return jsonify({'ok': True, 'password_enabled': True})
    return jsonify({'ok': False, 'error': _('Incorrect admin password')}), 403


@main_bp.route('/admin/lock', methods=['POST'])
def admin_lock():
    admin.lock()
    return jsonify({'ok': True})


@main_bp.route('/logout')
def logout():
    admin.lock()
    session.pop('authed', None)
    flash(_('Logged out.'), 'info')
    return redirect(url_for('main.login'))


def verify_telegram_init_data(init_data, bot_token, max_age=3600):
    """Verify Telegram Mini App initData."""

    if not init_data or not bot_token:
        raise ValueError('Missing authentication data')

    pairs = parse_qsl(init_data, keep_blank_values=True)

    # Reject duplicate fields to avoid ambiguous parsing.
    if len(dict(pairs)) != len(pairs):
        raise ValueError('Duplicate initData fields')

    data = dict(pairs)

    received_hash = data.pop('hash', None)

    if not received_hash or len(received_hash) != 64:
        raise ValueError('Missing or invalid hash')

    data_check_string = '\n'.join(
        f'{key}={value}'
        for key, value in sorted(data.items())
    )

    secret_key = hmac.new(
        b'WebAppData',
        bot_token.encode('utf-8'),
        hashlib.sha256
    ).digest()

    calculated_hash = hmac.new(
        secret_key,
        data_check_string.encode('utf-8'),
        hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        raise ValueError('Invalid Telegram signature')

    auth_date = int(data.get('auth_date', 0))
    now = int(time.time())

    if auth_date <= 0 or auth_date > now + 30:
        raise ValueError('Invalid authentication date')

    if now - auth_date > max_age:
        raise ValueError('Authentication expired')

    user = json.loads(data.get('user', '{}'))

    if not isinstance(user, dict) or not user.get('id'):
        raise ValueError('Telegram user not found')

    return user


@main_bp.route('/auth/telegram', methods=['POST'])
def telegram_auth():
    config = current_app.config['HOMEHUB_CONFIG']

    # Bot token is available only on the backend.
    bot_token = current_app.config.get('TELEGRAM_BOT_TOKEN')

    if not bot_token:
        current_app.logger.error('TELEGRAM_BOT_TOKEN is not configured')
        return jsonify({'error': 'Telegram auth is not configured'}), 503

    payload = request.get_json(silent=True) or {}
    init_data = payload.get('initData', '')

    try:
        user = verify_telegram_init_data(init_data, bot_token)

        telegram_id = int(user['id'])
        member_name = config.get('telegram_members', {}).get(telegram_id)

        if not member_name:
            return jsonify({
                'error': 'You are not registered in this HomeHub'
            }), 403

        # Regenerate the login state; do not grant admin privileges.
        session.pop('admin_unlocked', None)
        session['telegram_authenticated'] = True
        session['telegram_id'] = telegram_id
        session['telegram_user'] = member_name

        return jsonify({
            'ok': True,
            'user': member_name
        })

    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        return jsonify({
            'error': 'Invalid Telegram authentication'
        }), 401


from flask import abort, current_app, request, session, redirect, url_for, render_template, flash, jsonify
from ..blueprints import main_bp
from .. import admin
from .. import api
from .. import settings
from ..config import upload_limit_bytes
from ..models import db
from ..pages import redirect_from_htmx, switched_off_response
from ..rename import stale_page_response
from werkzeug.security import check_password_hash
from flask_babel import gettext as _, ngettext
from urllib.parse import urlsplit

# Endpoints that answer without the site password. The calendar feed checks its own
# token (calendar apps can't log in) and answers 404 to anything else.
_OPEN_ENDPOINTS = ('main.login', 'main.healthz', 'main.calendar_feed')
# Answers that hold nothing of the household, so they work before setup and while HomeHub is locked
_ALWAYS_OPEN = ('static', 'main.healthz')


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


def _remember_config_file(cfg) -> None:
    try:
        settings.remember_file(cfg)
        settings.note_site_password(cfg)
    except Exception:
        # Tried again with the next request
        db.session.rollback()
        current_app.logger.exception('Could not note what is in config.yml')


def _locked_response():
    """The site password was in a config.yml that is gone: nothing opens until the file is back."""
    current_app.logger.warning('config.yml is missing and held the site password, so HomeHub stays locked')
    if request.path.startswith('/api/'):
        return jsonify({'ok': False, 'error': _('HomeHub is locked: its config.yml is missing.')}), 503
    if request.endpoint == 'main.calendar_feed':
        abort(404)
    if request.headers.get('HX-Request') == 'true':
        return redirect_from_htmx(url_for('main.index'))
    return render_template('config_missing.html', config=current_app.config['HOMEHUB_CONFIG'], hide_user_ui=True), 503


@main_bp.before_app_request
def reload_config_and_auth():
    if _is_cross_site_write():
        current_app.logger.warning('Blocked a cross-site %s to %s', request.method, request.path)
        return _('This request came from another website and was blocked.'), 403
    try:
        settings.refresh()
        current_app.config['MAX_CONTENT_LENGTH'] = upload_limit_bytes(current_app.config['HOMEHUB_CONFIG'])
    except Exception:
        # A config.yml that is being edited, say: carry on with the settings of the last request
        current_app.logger.warning('Could not read the settings; carrying on with the last ones', exc_info=True)
    cfg = current_app.config.get('HOMEHUB_CONFIG', {})
    endpoint = request.endpoint or ''
    if endpoint in _ALWAYS_OPEN:
        return None
    _remember_config_file(cfg)
    if settings.is_locked(cfg):
        return _locked_response()
    if cfg.get('password_hash'):
        if not settings.is_signed_in() and not endpoint.startswith('static') and endpoint not in _OPEN_ENDPOINTS:
            # /api/v1 (app/api): a valid token gets through, anything else gets the API's own 401.
            # Every other page logs in as before; a token opens nothing outside /api/v1.
            if api.is_api_request():
                if not api.token_opens_gate():
                    return api.unauthorized_response()
            elif request.headers.get('HX-Request') == 'true':
                # An update of an open page after the login ran out: the login page replaces the whole page
                return redirect_from_htmx(url_for('main.login'))
            else:
                return redirect(url_for('main.login'))
    else:
        if endpoint == 'main.login':
            return redirect(url_for('main.index'))
    # After the site password too: one in config.yml also keeps strangers from the setup screen
    if endpoint not in ('main.setup', 'main.login') and settings.is_new(cfg):
        if api.is_api_request():
            return api.unauthorized_response()
        if endpoint == 'main.calendar_feed':
            abort(404)
        target = url_for('main.setup')
        return redirect_from_htmx(target) if request.headers.get('HX-Request') == 'true' else redirect(target)
    # After the site password, so nobody outside learns which features are on
    # The API says itself that it does not know an earlier name
    return switched_off_response() or (None if api.is_api_request() else stale_page_response())


@main_bp.route('/login', methods=['GET', 'POST'])
def login():
    config = current_app.config['HOMEHUB_CONFIG']
    if not config.get('password_hash'):
        return redirect(url_for('main.index'))
    # Same lockout as the admin password, counted separately for the site login
    client = 'login:' + (request.remote_addr or 'unknown')
    if request.method == 'POST':
        # Before the check, so a password that is changed meanwhile does not let this browser in
        mark = settings.login_mark()
        if admin.unlock_wait_seconds(client):
            # Still locked: the form below says so and counts down
            pass
        elif check_password_hash(config.get('password_hash'), request.form.get('password', '')):
            admin.clear_failed_attempts(client)
            settings.sign_in(mark)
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

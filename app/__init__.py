from flask import Flask, session
from flask_sqlalchemy import SQLAlchemy
from .config import CONFIG_PATH, load_config, upload_limit_bytes
import logging
import os
import secrets
import click
from datetime import datetime, timezone

db = SQLAlchemy()


_JOURNAL_MODES = {'WAL', 'DELETE', 'TRUNCATE', 'PERSIST'}


def _tune_sqlite(dbapi_connection, _connection_record):
    """WAL lets readers carry on while one request writes; the timeout waits for a lock instead of failing.

    SQLITE_JOURNAL_MODE=DELETE goes back to the old mode, for a data folder on a network share.
    """
    mode = (os.environ.get('SQLITE_JOURNAL_MODE') or 'WAL').strip().upper()
    if mode not in _JOURNAL_MODES:
        mode = 'WAL'
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(f'PRAGMA journal_mode={mode}')
        cursor.execute('PRAGMA busy_timeout=5000')
    except Exception:
        logging.getLogger(__name__).warning('Could not switch SQLite to WAL mode; carrying on without it')
    finally:
        cursor.close()


def _load_or_create_secret_key(data_dir: str) -> str:
    path = os.path.join(data_dir, 'secret_key')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            existing = f.read().strip()
        if existing:
            return existing
    except FileNotFoundError:
        pass
    except OSError:
        logging.getLogger(__name__).warning('Could not read %s; using a temporary secret key', path)
        return secrets.token_hex(32)
    secret = secrets.token_hex(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(secret)
    except OSError:
        logging.getLogger(__name__).warning('Could not write %s; sessions will reset on restart', path)
    return secret


def create_app(test_config: dict | None = None):
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
    templates_dir = os.path.join(base_dir, 'templates')
    static_dir = os.path.join(base_dir, 'static')

    app = Flask(
        __name__,
        template_folder=templates_dir,
        static_folder=static_dir,
    )

    # Paths
    data_dir = os.path.join(base_dir, 'data')
    uploads_dir = os.path.join(base_dir, 'uploads')
    media_dir = os.path.join(base_dir, 'media')
    pdfs_dir = os.path.join(base_dir, 'pdfs')
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(uploads_dir, exist_ok=True)
    os.makedirs(media_dir, exist_ok=True)
    os.makedirs(pdfs_dir, exist_ok=True)

    # SQLite DB file at an absolute path to avoid driver path issues
    db_path = os.path.join(base_dir, 'data', 'app.db')
    app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + db_path
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    # SECRET_KEY from env, else one generated once and kept in data/ so restarts don't log everyone out
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY') or _load_or_create_secret_key(data_dir)
    # There are no CSRF tokens (forms are simple and the app runs on a home network).
    # Lax keeps the session cookie off requests that other sites make in the background.
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

    # Load config.yml; what was saved in the app joins it below, once the database is ready
    app.config['HOMEHUB_CONFIG'] = load_config()

    # Allow tests to override configuration (database, testing flag, etc.)
    if test_config:
        app.config.update(test_config)

    db.init_app(app)

    from . import i18n
    i18n.init_app(app)

    from . import pages
    pages.init_app(app)

    from . import web_speed
    web_speed.init_app(app)

    # Ensure models are imported before creating tables
    with app.app_context():
        from . import models  # noqa: F401 ensures model metadata is registered
        if db.engine.dialect.name == 'sqlite':
            from sqlalchemy import event
            event.listen(db.engine, 'connect', _tune_sqlite)
        db.create_all()
        # Upgrade older SQLite files in place (adds missing columns and tables).
        # Skipped in testing so tests never touch the real database file.
        if not app.config.get('TESTING'):
            from . import migrations
            migrations.run(db_path, pdf_dir=pdfs_dir)
        from . import settings
        if 'HOMEHUB_CONFIG' not in (test_config or {}):
            settings.refresh()
            settings.remember_file(app.config['HOMEHUB_CONFIG'])
            if settings.file_is_gone():
                app.logger.warning('HomeHub used a config.yml before, and it is missing now (%s). '
                                   'Put it back and restart.', CONFIG_PATH)
        app.config['MAX_CONTENT_LENGTH'] = upload_limit_bytes(app.config['HOMEHUB_CONFIG'])

    from .blueprints import main_bp
    from . import undo  # noqa: F401 registers the /undo route
    from . import trash as _trash  # the Trash page and flask trash
    _trash.init_app(app)
    # Register modular route modules to attach endpoints to main_bp
    from .blueprints import auth  # noqa: F401
    from .blueprints import dashboard  # noqa: F401
    from .blueprints import home  # noqa: F401
    from .blueprints import calendar_page  # noqa: F401
    from .blueprints import notes  # noqa: F401
    from .blueprints import uploads  # noqa: F401
    from .blueprints import shortener  # noqa: F401
    from .blueprints import shopping  # noqa: F401
    from .blueprints import recipes  # noqa: F401
    from .blueprints import expiry  # noqa: F401
    from .blueprints import media_pdfs  # noqa: F401
    from .blueprints import expenses  # noqa: F401
    from .blueprints import expense_import  # noqa: F401
    from .blueprints import chores  # noqa: F401
    from .blueprints import qr  # noqa: F401
    from .blueprints import weather  # noqa: F401
    from .blueprints import backups  # noqa: F401
    from .blueprints import calendar_feed  # noqa: F401
    from .blueprints import search  # noqa: F401
    from .blueprints import api_admin  # noqa: F401
    from .blueprints import setup  # noqa: F401
    from .blueprints import settings as _settings_page  # noqa: F401
    app.register_blueprint(main_bp)
    from . import api as _api
    _api.init_app(app)

    @app.errorhandler(413)
    def upload_too_large(_err):
        from flask import flash, jsonify, redirect, request
        from flask_babel import gettext as _
        limit_mb = (app.config.get('MAX_CONTENT_LENGTH') or 0) // (1024 * 1024)
        message = _('Upload is too large. The limit is %(limit)s MB.', limit=limit_mb)
        if request.is_json or request.path.startswith('/api/'):
            return jsonify({'ok': False, 'error': message}), 413
        flash(message, 'error')
        # Only go back to a page on this site; an outside Referer would make this an open redirect
        from urllib.parse import urlsplit
        ref = urlsplit(request.referrer or '')
        if ref.netloc and ref.netloc != request.host:
            return redirect('/')
        # The target is one of the app's own pages (a plain GET route), never text taken from the Referer,
        # so tricks like "/\evil.example" cannot lead off the site. The query string is not kept;
        # the upload pages (/upload, /pdfs) do not use one.
        back = '/'
        for rule in app.url_map.iter_rules():
            if not rule.arguments and 'GET' in (rule.methods or ()) and rule.rule == ref.path:
                back = rule.rule
                break
        return redirect(back)

    # Pages that read ?user= on the server; the ?user=Name link (base.html) leaves it in their address
    user_param_endpoints = {
        'main.backups_page', 'main.restore_preview', 'main.restore_upload_preview',
        'main.edit_chore', 'main.edit_recipe', 'main.api_access_page', 'main.api_access_activity',
        'main.settings_page', 'main.save_settings', 'main.rename_member', 'main.new_feed_link',
    }

    @app.context_processor
    def inject_auth_state():
        from flask import request
        from . import admin as _admin, settings as _settings
        from .rename import earlier_names
        return {
            'is_authed': _settings.is_signed_in(),
            'admin_password_enabled': _admin.admin_password_enabled(),
            'admin_unlocked': _admin.admin_unlocked(),
            'keeps_user_param': request.endpoint in user_param_endpoints,
            'earlier_names': earlier_names(app.config['HOMEHUB_CONFIG']),
        }

    @app.cli.command('set-admin-password')
    @click.option('--clear', is_flag=True, help='Remove the admin password so admin is open to everyone again.')
    def set_admin_password_command(clear):
        """Set or reset the password required to act as admin."""
        from . import admin as _admin
        if clear:
            _admin.clear_admin_password()
            click.echo('Admin password removed. Anyone can switch to the admin user again.')
            return
        password = click.prompt('New admin password', hide_input=True, confirmation_prompt=True)
        if len(password) < _admin.ADMIN_PASSWORD_MIN_LENGTH:
            raise click.ClickException(f'Password must be at least {_admin.ADMIN_PASSWORD_MIN_LENGTH} characters.')
        _admin.set_admin_password(password)
        click.echo('Admin password saved. Switching to the admin user now asks for it.')

    @app.cli.command('backup')
    @click.option('--output', type=click.Path(dir_okay=False), help='Where to write the zip (default: data/backups/).')
    @click.option('--include-media', is_flag=True, help='Also back up media/ (downloaded videos and audio; can be large).')
    @click.option('--no-config', is_flag=True, help='Leave config.yml out (it may contain the site password in plain text).')
    def backup_command(output, include_media, no_config):
        """Write a backup zip of the database, secret key, uploads, PDFs and config.yml."""
        from . import backup as _backup
        parts = ['database', 'uploads', 'pdfs'] + (['media'] if include_media else []) + ([] if no_config else ['config'])
        try:
            path = _backup.create_backup(output, parts=parts)
        except _backup.BackupError as exc:
            raise click.ClickException(str(exc))
        click.echo(f'Backup written to {path}')
        if not no_config:
            click.echo('Backups that include config.yml may contain the site password in plain text. Keep them somewhere safe.')

    @app.cli.command('restore')
    @click.argument('path', type=click.Path(exists=True, dir_okay=False))
    @click.option('--yes', is_flag=True, help='Do not ask for confirmation.')
    def restore_command(path, yes):
        """Replace the current data with a backup zip made by `flask backup`."""
        from . import backup as _backup
        from . import migrations
        try:
            manifest = _backup.validate_backup(path)
        except _backup.BackupError as exc:
            raise click.ClickException(str(exc))
        click.echo(f"Backup from {manifest.get('created_at') or 'an unknown date'} contains: {', '.join(manifest['parts'])}")
        if not yes:
            click.confirm('This replaces the current data with the backup. A safety backup is made first. Continue?', abort=True)
        try:
            result = _backup.restore_backup(path)
        except _backup.BackupError as exc:
            raise click.ClickException(str(exc))
        if result['safety_backup']:
            click.echo(f"Safety backup of the previous data: {result['safety_backup']}")
        if result['config_from_backup']:
            click.echo(f"config.yml was not changed. The backup's copy is in {result['config_from_backup']}; "
                       'copy over the settings you want into config.yml.')
        paths = _backup.paths()
        if not migrations.run(paths['db'], pdf_dir=paths['pdfs']):
            click.echo('Some database upgrade steps failed; they are retried when the app starts.')
        click.echo('Restore complete. Restart HomeHub now so it picks up the restored data, '
                   'for example: docker compose restart homehub')
    
    # Static URLs carry the file's mtime so the service worker and browsers fetch fresh copies after an update
    @app.template_global('asset_url')
    def asset_url(filename):
        from flask import url_for
        try:
            version = int(os.path.getmtime(os.path.join(app.static_folder, filename)))
        except OSError:
            return url_for('static', filename=filename)
        return url_for('static', filename=filename, v=version)

    # Timestamps are stored as naive UTC; show them in the server's local time (set with TZ)
    @app.template_filter('localtime')
    def localtime_filter(value, fmt='%Y-%m-%d %H:%M'):
        if not isinstance(value, datetime):
            return value
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        from .i18n import format_local_datetime
        return format_local_datetime(value.astimezone(), fmt)

    # Add Jinja2 filter for JSON parsing
    @app.template_filter('from_json')
    def from_json_filter(s):
        import json
        try:
            return json.loads(s) if s else []
        except (ValueError, TypeError):
            return []

    return app

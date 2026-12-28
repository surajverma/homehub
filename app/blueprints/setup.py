"""The setup screen of a brand-new install. app/settings.py decides when that is, and saves the answers once."""
from flask import current_app, flash, g, redirect, render_template, request, session, url_for
from flask_babel import gettext as _

from .. import admin, settings, settings_form as form
from ..blueprints import main_bp
from ..i18n import available_languages

FAMILY_ROWS = 3


def _browser_language() -> str:
    codes = {code.replace('_', '-'): code for code in available_languages()}
    return codes.get(request.accept_languages.best_match(list(codes)) or '', 'en')


def _admin_password() -> str | None:
    """The new admin password. None when one was already set on the server: then the form has to know it, or
    anyone who finds this screen first could go around it."""
    if admin.admin_password_enabled():
        form.known_admin_password('admin_password')
        return None
    password = form.new_password('admin_password', admin.ADMIN_PASSWORD_MIN_LENGTH)
    if not password:
        raise form.FormError(_('Choose an admin password.'))
    return password


def _show(error: str | None = None):
    chosen = set(request.form.getlist('feature') if request.method == 'POST' else form.NEW_INSTALL_FEATURES)
    return render_template(
        'setup.html', config=current_app.config['HOMEHUB_CONFIG'], hide_user_ui=True, error=error,
        name=request.form.get('instance_name', ''), languages=available_languages(),
        language=request.form.get('language') or g.setup_language,
        members=request.form.getlist('member_name')[:form.MAX_ROWS] or [''] * FAMILY_ROWS,
        features=form.features(), chosen=chosen, has_admin_password=admin.admin_password_enabled(),
        password_min=admin.ADMIN_PASSWORD_MIN_LENGTH, name_max=form.NAME_MAX_LENGTH, title_max=form.TITLE_MAX_LENGTH,
    ), 400 if error else 200


@main_bp.route('/setup', methods=['GET', 'POST'])
def setup():
    if not settings.is_new(current_app.config['HOMEHUB_CONFIG']):
        return redirect(url_for('main.index'))
    g.setup_language = _browser_language()
    if request.method == 'GET':
        return _show()
    try:
        values = {
            'instance_name': form.household_name(),
            'language': form.language(),
            'admin_name': 'Administrator',
            'family_members': form.members('Administrator'),
            'feature_toggles': form.chosen_features(),
        }
        site_password = form.new_password('site_password', form.SITE_PASSWORD_MIN_LENGTH)
        admin_password = _admin_password()
    except form.FormError as problem:
        return _show(str(problem))
    if not settings.finish_setup(values, admin_password, site_password):
        # Someone finished it in another window
        return redirect(url_for('main.index'))
    g.setup_language = None
    # Whoever set it up knows both passwords
    session['authed'] = bool(site_password)
    admin.unlock_session()
    flash(_('HomeHub is ready. Choose who you are to begin.'), 'success')
    return redirect(url_for('main.index'))

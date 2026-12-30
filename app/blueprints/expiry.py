from flask import render_template, request, current_app, flash
from flask_babel import gettext as _
from datetime import datetime, date
from ..models import db, ExpiryItem
from ..blueprints import main_bp
from ..admin import can_modify
from ..pages import back_to, number_arg, plain
from ..security import sanitize_text
from ..undo import row_restorer, trash_info, trash_row


def days_left(item: ExpiryItem, today: date):
    """Days until the item expires (negative once past), or None without a date."""
    try:
        return (item.expiry_date - today).days
    except Exception:
        return None


@main_bp.route('/expiry', methods=['GET', 'POST'])
def expiry():
    if request.method == 'POST':
        name, expiry_date = _form_values()
        if not name or not expiry_date:
            flash(_('Give the item a name and a date.'), 'error')
            return back_to('main.expiry')
        db.session.add(ExpiryItem(name=name, expiry_date=expiry_date, creator=sanitize_text(request.form['creator'])))
        db.session.commit()
        flash(_('Item added.'), 'success')
        return back_to('main.expiry')
    items = ExpiryItem.query.order_by(ExpiryItem.expiry_date.asc()).all()
    today = date.today()
    # Annotate with days_left for template logic
    enriched = []
    for it in items:
        enriched.append((it, days_left(it, today)))
    config = current_app.config['HOMEHUB_CONFIG']
    return render_template('expiry.html', items=enriched, today=today, editing=number_arg('edit'), config=config)


def _form_values() -> tuple:
    """The name and date from the add and edit forms; the date is None when it is not one."""
    try:
        expiry_date = datetime.strptime(request.form['expiry_date'], '%Y-%m-%d').date()
    except ValueError:
        expiry_date = None
    return sanitize_text(request.form['name']), expiry_date


@main_bp.route('/expiry/edit/<int:item_id>', methods=['POST'])
def edit_expiry(item_id):
    it = db.get_or_404(ExpiryItem, item_id)
    if not can_modify(sanitize_text(request.form.get('user')), it.creator):
        flash(_('Not allowed to edit item.'), 'error')
        return back_to('main.expiry')
    name, expiry_date = _form_values()
    if not name or not expiry_date:
        flash(_('Give the item a name and a date.'), 'error')
        return back_to('main.expiry', 'edit')
    it.name, it.expiry_date = name, expiry_date
    db.session.commit()
    flash(_('Item updated.'), 'success')
    return back_to('main.expiry')


@main_bp.route('/expiry/delete/<int:item_id>', methods=['POST'])
def delete_expiry(item_id):
    it = db.get_or_404(ExpiryItem, item_id)
    user = sanitize_text(request.form['user'])
    if can_modify(user, it.creator):
        trash_expiry_item(it, user, _('%(item)s moved to the trash.', item=plain(it.name)))
    else:
        flash(_('Not allowed to delete item.'), 'error')
    return back_to('main.expiry', 'edit')


def trash_expiry_item(item: ExpiryItem, deleted_by: str, message: str | None = None) -> str:
    """Move an expiry tracker item to the trash (restorable for 7 days). Commits."""
    return trash_row('expiry_item', item, trash_info('expiry', item.name, item.creator, deleted_by), message)


row_restorer('expiry_item', ExpiryItem)

from flask import render_template, request, redirect, url_for, current_app, flash, jsonify
from flask_babel import gettext as _
from ..models import db, Recipe
from ..blueprints import main_bp, json_error_response
from ..admin import can_modify
from ..pages import back_to, form_tags, number_arg, plain, selected_tags, stored_tags, tag_summary, with_any_tag
from ..security import sanitize_text, sanitize_html, is_http_url
from ..undo import row_restorer, trash_info, trash_row
from types import SimpleNamespace
import json


def recipe_link_ok(link) -> bool:
    """A recipe link is optional; when given it must be an http(s) address."""
    return not link or is_http_url(link)


def recipe_has_body(ingredients, instructions) -> bool:
    """A recipe needs ingredients or instructions (or both)."""
    return bool(ingredients and ingredients.strip()) or bool(instructions and instructions.strip())


def _recipe_form(form: SimpleNamespace):
    return render_template('recipe_form.html', form=form, all_tags=tag_summary(Recipe.query.all()),
                           config=current_app.config['HOMEHUB_CONFIG'])


@main_bp.route('/recipes', methods=['GET', 'POST'])
def recipes():
    if request.method == 'POST':
        recipe_id = request.form.get('recipe_id', type=int)
        form = SimpleNamespace(
            id=recipe_id or '',
            title=sanitize_text(request.form['title']),
            link=sanitize_text(request.form.get('link')),
            ingredients=sanitize_html(request.form.get('ingredients', '')),
            instructions=sanitize_html(request.form.get('instructions', '')),
            tags=form_tags(),
        )
        creator = sanitize_text(request.form['creator'])
        if not recipe_link_ok(form.link):
            flash(_('Invalid link URL.'), 'error')
            return _recipe_form(form)
        if not recipe_has_body(form.ingredients, form.instructions):
            flash(_('Please add ingredients or instructions (or both).'), 'error')
            return _recipe_form(form)
        if recipe_id:
            recipe = db.get_or_404(Recipe, recipe_id)
            if not can_modify(creator, recipe.creator):
                flash(_('Not allowed to edit recipe.'), 'error')
                return redirect(url_for('main.recipes'))
            message = _('Recipe updated.')
        else:
            recipe = Recipe(creator=creator)
            db.session.add(recipe)
            message = _('Recipe added.')
        recipe.title, recipe.link = form.title, form.link
        recipe.ingredients, recipe.instructions = form.ingredients, form.instructions
        recipe.tags = json.dumps(form.tags)
        db.session.commit()
        flash(message, 'success')
        return redirect(url_for('main.recipes', open=recipe.id))
    recipes_list = Recipe.query.order_by(Recipe.timestamp.desc()).all()
    tags = selected_tags()
    return render_template(
        'recipes.html',
        recipes=with_any_tag(recipes_list, tags),
        all_tags=tag_summary(recipes_list),
        tags=tags,
        opened=number_arg('open'),
        config=current_app.config['HOMEHUB_CONFIG'],
    )


@main_bp.route('/recipes/new')
def new_recipe():
    return _recipe_form(SimpleNamespace(id='', title='', link='', ingredients='', instructions='', tags=[]))


@main_bp.route('/recipes/edit/<int:recipe_id>')
def edit_recipe(recipe_id):
    rec = db.get_or_404(Recipe, recipe_id)
    user = sanitize_text(request.args.get('user', ''))
    if not can_modify(user, rec.creator or ''):
        flash(_('Not allowed to edit recipe.'), 'error')
        return redirect(url_for('main.recipes'))
    return _recipe_form(SimpleNamespace(id=rec.id, title=rec.title, link=rec.link or '', ingredients=rec.ingredients or '',
                                        instructions=rec.instructions or '', tags=stored_tags(rec.tags)))


@main_bp.route('/recipes/delete/<int:recipe_id>', methods=['POST'])
def delete_recipe(recipe_id):
    recipe = db.get_or_404(Recipe, recipe_id)
    user = sanitize_text(request.form['user'])
    if can_modify(user, recipe.creator):
        trash_recipe(recipe, user, _('%(title)s moved to the trash.', title=plain(recipe.title)))
    else:
        flash(_('Not allowed to delete recipe.'), 'error')
    return back_to('main.recipes', 'tag')


def trash_recipe(recipe: Recipe, deleted_by: str, message: str | None = None) -> str:
    """Move a recipe to the trash (restorable for 7 days). Commits."""
    return trash_row('recipe', recipe, trash_info('recipes', recipe.title, recipe.creator, deleted_by), message)


row_restorer('recipe', Recipe)


@main_bp.route('/api/recipes/<int:recipe_id>/tags', methods=['POST'])
def update_recipe_tags(recipe_id):
    """Update tags for a recipe via API (similar to chores/shopping)"""
    recipe = db.get_or_404(Recipe, recipe_id)
    try:
        data = request.get_json(force=True) or {}
        user = sanitize_text(str(data.get('user', '')))
        if not can_modify(user, recipe.creator or ''):
            return jsonify({"ok": False, "error": "not allowed"}), 403
        tags = data.get('tags', [])
        if not isinstance(tags, list):
            tags = []
        cleaned = []
        for t in tags:
            if isinstance(t, str):
                cleaned.append(sanitize_text(t))
        recipe.tags = json.dumps(cleaned)
        db.session.commit()
        return jsonify({"ok": True, "id": recipe.id, "tags": cleaned})
    except Exception:
        return json_error_response('Could not update tags for recipe %s', recipe_id)


@main_bp.route('/api/recipes', methods=['GET'])
def api_get_recipes():
    """Get recipes with optional tag filtering"""
    tags = request.args.get('tags')
    items = Recipe.query.order_by(Recipe.timestamp.desc()).all()
    if tags:
        try:
            sel = json.loads(tags)
            if isinstance(sel, list) and sel:
                def match(item_tags):
                    try:
                        arr = json.loads(item_tags or '[]')
                    except Exception:
                        arr = []
                    return any(t in arr for t in sel)
                items = [i for i in items if match(i.tags)]
        except Exception:
            pass
    
    result = []
    for r in items:
        try:
            tags_arr = json.loads(r.tags or '[]')
        except Exception:
            tags_arr = []
        result.append({
            'id': r.id,
            'title': r.title,
            'link': r.link,
            'creator': r.creator,
            'timestamp': r.timestamp.isoformat() if r.timestamp else None,
            'tags': tags_arr,
            'ingredients': r.ingredients,
            'instructions': r.instructions,
        })
    return jsonify(result)

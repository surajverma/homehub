# Design rules

How HomeHub's pages look and update. Read this before you change a page or add one, so the modules keep feeling like one app. The building blocks are in `templates/_ui.html` and `static/input.css`; use them before you write new ones.

## The page

- A page extends `layout`, not `base.html`: `{% extends layout %}`. The same template then answers a normal visit with the whole page and an htmx update with only its content (`app/pages.py`).
- Blocks: `heading` (the title in the top bar and the browser tab), `subheading`, `topbar_actions`, `content`, `scripts` and, rarely, `extra_head`.
- The page starts with one quiet line (`ui.page_lead`) that says what is in the list, with links such as Trash on the right. No cards with instructions: a page should explain itself.
- The most common action comes first and is always visible, such as the "add" field above a list. Anything needed less often sits behind "Due date or repeat" style `<details>`, an edit form or the row's own buttons.
- One primary button per form. Everything else is `btn-secondary` or `btn-ghost`; `btn-danger` is only for the button that confirms something destructive.

## Lists

- A list is `<ul class="card rows">` with one `<li class="row">` per record: a tick button if it can be finished, then `row-main` with a `row-title` and one `row-meta` line, then `row-actions`.
- Give each row and each list an `id` (`shopping-12`, `openChores`). An update moves rows instead of redrawing them only when it can recognise them.
- Editing happens in the row: `?edit=ID` renders that row as a form (`row-form`). A form too big for a row, such as a recipe, gets its own page.
- An empty list says so with `ui.empty` and an icon.
- Tags are `ui.tag`, their colour comes from the tag's text, so a tag looks the same everywhere and for everyone. People are `ui.person`, with their own colour.
- Dates are said the way people say them (`|day_name`: Today, Tomorrow, Tue, Dec 29), times with `|clock_time` or `|short_time`. Late is `is-late`, due today is `is-soon`; never colour alone, the words say it too.
- Text people typed is shown with `|plain`, inside Jinja's normal escaping. Never `|plain|safe`.
- Amounts go through `money` (`app/expense_view.py`), which puts in the currency, the commas and the decimals.

## Colours, sizes and motion

- Colours come from the variables in `static/input.css` (`--primary-color`, `--text-color`, `--kind-chore`...), because people set their own theme. Use `--primary-text` for coloured text: it is adjusted to stay readable on the card.
- A page is at most `--page-width` wide: 73.75rem, 100rem on screens from 1600 px and 137.5rem from 2200 px, where Home has three columns. The column beside a list is `--side-width`. Settings and pages that are one form stay narrow.
- Check light and dark, and at 2517×1366 (a 4K monitor), 1920×1080, 1440×900, 1280×600 and 390×844. Phones get their own layout, not a shrunken one: one column, and buttons at least 40 px high.
- Motion is short and only shows where something went. It is off for people who ask their device for reduced motion.
- Every button has words or an `aria-label`, everything works with the keyboard, and the focus is always visible.

## Updating without a reload

HomeHub uses [htmx 4](https://four.htmx.org). A form or link is written so it works as plain HTML, and `hx-boost="true"` on it makes the browser update the page in place. `base.html` sets the rest once, around the whole page. An update leaves the page scrolled where it was, and an `autofocus` field in what opened gets the focus and is brought into view.

- **Routes do not change for htmx.** A POST saves and redirects, as always. Redirect with `back_to('main.shopping', 'tag', 'show')`, which keeps the filter the person was looking at; the named parameters are the only thing taken from the old address.
- **Messages** use `flash()` and `offer_undo()`. They appear as toasts at the bottom of the screen.
- **What is on the screen has an address.** A filter, an open recipe or a row being edited is a query parameter, so reload and the back button do what people expect: a link adds a step to go back to, saving or cancelling a form does not.
- **Nothing jumps.** What opens in place of a row or a button is as tall as what it replaces where that is possible, and a message gets a line that is already there (`.rename-note`).
- **Put `hx-boost="true"` on the form or link itself.** Leave it off downloads, uploads and links to other pages, which stay normal page loads.
- **Forms.** `ui.user_field()` for who is asking, `data-reset` to empty an "add" form after it saved, `data-first` on the field that gets the focus back. `hx-morph-skip` keeps an element, and what is typed in it, as it is during an update. `data-live` on a search or filter form sends it as soon as something is chosen, and shortly after typing stops.
- **Search.** A new module that holds things people look for gets a function in `KINDS` (`app/blueprints/search.py`), which links each result to the `id` of its row. `templates/_search_results.html` shows the results both in the box over a page (Ctrl+K) and on `/search`.
- **Features that are off.** `FEATURE_PATHS` in `app/pages.py` says which addresses belong to which line of `feature_toggles`; they answer "not found" while it is off. Add a new module's addresses there, and do not link to them from other pages without `feature_on`.
- **Permissions.** `data-owner="Priya"` shows an element to Priya and the admin, `data-not-owner` to everyone else, `admin-only` to the admin and `not-admin` to everyone but the admin. That is only a convenience for the reader: the route checks with `can_modify` or `is_admin` every time.
- **Deleting** asks first (`data-confirm`, or `ui.delete_form`) and goes to the trash with an Undo.
- **Page scripts** go in the `scripts` block. Listen on `document`, or do the set-up in `HomeHub.onPage(fn)`, which runs again after every update. After changing something with `fetch`, call `HomeHub.refresh()`.
- Use JavaScript for what HTML cannot do (drag and drop, charts, suggestions while typing), not to build pages: lists are rendered by the server.
- Never put text people typed into an `hx-` attribute, except as a value inside an address made with `url_for`.

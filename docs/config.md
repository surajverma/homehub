# Every setting in config.yml

`config.yml` is optional. Without it, HomeHub shows a setup screen at the first start and keeps its settings in its own database, where the admin changes them under **Settings**. Use the file if you prefer your settings in a file, or want to be sure nobody changes them in the app.

## Which one counts

For each setting: `config.yml` first, then the Settings page, then the default.

- A setting that is in the file is shown on the Settings page as "Set in config.yml" and cannot be changed there.
- A setting that is missing from the file, or empty (`password: ""`), can be changed on the page. In a block such as `weather`, this goes for each line on its own.
- Changes to the file are usually picked up on the next page load. If one is not, restart HomeHub (`docker compose restart homehub`).

## Moving from the file to the Settings page

1. Sign in as the admin and open **Settings**. It needs the [admin password](../README.md#admin-password-optional).
2. Press **Move my settings**. HomeHub copies everything from the file, passwords and colours included. Nothing changes yet, because the file still wins.
3. On the server, in the HomeHub folder:

   ```bash
   docker compose down
   mv config.yml config.yml.old
   docker compose up -d
   ```

   `docker compose restart` is not enough: Docker refuses to start the existing container without the file. After `up`, Docker leaves an empty folder called `config.yml`. That is fine, or remove the `config.yml` line from `compose.yml` to be rid of it.

HomeHub starts with the same settings, and all of them can now be changed on the page. To go back to the file: `docker compose down`, delete the empty `config.yml` folder, rename the file back, `docker compose up -d`.

If the file goes missing without this step, HomeHub does not show the setup screen again. When the site password was in the file, HomeHub stays locked until the file is back.

## Renaming someone

On **Settings**, press the pencil beside a family member or the admin. The new name appears everywhere HomeHub recorded the old one: who added something, who paid, splits, budgets, statuses, the trash and the API activity. Balances stay the same. Text that people typed, such as notes, recipes and tags, is not changed.

- HomeHub makes a backup first (under **Backups**, as a safety backup), and changes everything or nothing.
- A name that is already on something, also from someone who left, cannot be chosen: the two people could not be told apart afterwards.
- Browsers that were used under the old name carry on under the new one. Home Assistant, Hermes and other clients of the [API](api.md) that send the old name in `by` have to be changed by hand.
- A name that is set in `config.yml` cannot be renamed here. Move your settings first (above). Changing a name in the file only changes the list, not what is saved.

Removing someone (the cross) asks first when you save, and says if they still owe money or get some back. Everything they added stays, under their name.

## The whole file

Quotes are optional, also around hex colours such as `#2563eb`. Delete anything you do not need, but keep every line of `feature_toggles`: most features count as off when their line is missing.

```yaml
# ---------------------------------------------------------------------------
# BASICS
# ---------------------------------------------------------------------------

instance_name: "My Home Hub" # shown in the sidebar and the browser tab

# UI language for the whole household: a code from "Supported languages" in the README.
# Anything else falls back to English.
language: en

# The admin manages settings, budgets and backups. To protect it with a password, run:
#   docker exec -it homehub flask set-admin-password
admin_name: "Administrator"

# Everyone in the household, as they appear in the user picker, splits and chores.
# To give someone their own chart colour, see "Colours" under OPTIONAL.
family_members:
  - Mom
  - Dad
  - Dipanshu
  - Vivek
  - India

# ---------------------------------------------------------------------------
# FEATURES
# ---------------------------------------------------------------------------

# true switches a feature on. false switches it off: it leaves the menu and its pages and
# links stop opening, but what was saved in it is kept. Keep every line: for most features
# a missing line counts as false (calendar, expense_tracker, who_is_home and
# personal_status are the exceptions and stay on).
feature_toggles:
  notes: true
  shared_cloud: true # shared file uploads
  shopping_list: true
  calendar: true
  chores: true # to-do list and chores
  recipes: true
  expiry_tracker: true
  expense_tracker: true
  who_is_home: true # Home page: who is home right now
  personal_status: true # Home page: a short status per person
  # Extra tools, off unless you want them
  url_shortener: false
  media_downloader: false
  pdf_compressor: false
  qr_generator: false

# ---------------------------------------------------------------------------
# OPTIONAL: delete any block you do not need
# ---------------------------------------------------------------------------

# Site password, asked once per browser. Without it (or left empty) anyone on your
# network can open HomeHub.
password: ""

# Largest upload (Shared Cloud, PDFs) in MB. 0 removes the limit. Default: 1024.
max_upload_mb: 1024

# Colours for people in the expense charts: a colour name (teal, red) or hex.
# Without one, each person gets a colour from the default palette by their place in
# family_members, and the admin comes after the family. To pick one, write that person
# in family_members as a name with a colour:
#   family_members:
#     - Mom
#     - name: Dad
#       color: "#7c3aed"
# admin_color: "#0d9488"

# Reminders and calendar. Without this block: 12-hour times, weeks starting on Sunday,
# and reminders without categories.
reminders:
  time_format: 12h # 12h or 24h
  calendar_start_day: sunday # a weekday name (sunday to saturday) or 0-6, where 0 is Sunday
  # Categories to pick from when adding a reminder. key: short id (lowercase, no spaces),
  # label: the name shown, color: a colour name or hex.
  categories:
    - key: health
      label: Health
      color: "#dc2626"
    - key: bills
      label: Bills
      color: "#0d9488"
    - key: school
      label: School
      color: "#7c3aed"
    - key: family
      label: Family
      color: "#2563eb"

# Calendar subscription feed: HomeHub reminders, with alerts, in the calendar app on your
# phone or computer. Read-only. Off while the token is empty. Make a token (16+ characters):
#   python -c "import secrets; print(secrets.token_urlsafe(32))"
# and subscribe to http://<your-homehub>/calendar.ics?token=<token>. Anyone with the link
# can read your reminders; change the token to revoke it (no restart needed).
calendar_feed:
  token: ""
  alerts: true # false = events without phone alerts

# JSON API and MCP endpoint for Home Assistant, scripts and AI agents (/api/v1/). There is no
# setting here: it is off until you create a token under Admin tools > API access, or with
#   docker exec -it homehub flask api-token create NAME --tool presence=write ...
# See docs/api.md.

# Weather widget on the Home page (Open-Meteo, no account needed). Off unless enabled.
weather:
  enabled: false
  label: "" # place name shown on the widget; empty hides it
  latitude: "" # empty: use the browser's location
  longitude: "" # empty: use the browser's location
  timezone: "" # e.g. "Asia/Kolkata" or "America/New_York"; empty: detected automatically
  units: metric # metric or imperial
  view: compact # compact, or detailed (adds today's sunrise, sunset, UV, rain chance, high and low)

# Colours of the app. Without this block HomeHub uses its default blue look.
theme:
  primary_color: "#1d4ed8"
```

The other lines `theme` can have are under [Theming](../README.md#theming) in the README.

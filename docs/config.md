# Settings and config.yml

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

## Writing the file

Copy [`config-example.yml`](../config-example.yml) to `config.yml`. It has every setting, with an explanation, and all of them are switched off by a `#` in front. Take that `#` away from the ones you want to set here, and leave the rest: HomeHub asks for them, or the admin chooses them under **Settings**.

Some settings are lines under another one, indented by two spaces. Those only count when the line above them has no `#` either. To set the weather units, both of these need to be uncommented:

```yaml
weather:
  units: imperial
```

- A new HomeHub still shows its setup screen, and leaves out what the file already sets. Only with `family_members` in the file does it open straight away. With `password` in the file, it asks for that before the setup screen.
- Quotes are optional, also around hex colours such as `#2563eb`.
- For a HomeHub that has never saved features on the Settings page, a line of `feature_toggles` that is missing counts as off, except for `calendar`, `expense_tracker`, `who_is_home` and `personal_status`.
- If HomeHub looks unchanged after an edit, `docker logs homehub` says when the file could not be read.

More about the colours: [Theming](../README.md#theming) in the README.

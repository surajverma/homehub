// Copies the fonts, icons and htmx that HomeHub serves itself from node_modules to static/vendor/,
// so no page needs the internet to look right. Runs as part of `npm run build:css`.
// Versions are pinned in package.json.
import { copyFileSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { basename, dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const out = join(root, 'static', 'vendor');
const files = join(out, 'files');

const packageDir = (name) => join(root, 'node_modules', ...name.split('/'));
const versionOf = (name) => JSON.parse(readFileSync(join(packageDir(name), 'package.json'), 'utf8')).version;

// Copies the woff2 files a stylesheet uses and points its links at the copies. The version in each link
// lets browsers keep a file for good (see cache_static in app/web_speed.py) and still notice an update.
function stylesheet(name, path) {
    const source = join(packageDir(name), path);
    const version = versionOf(name);
    return readFileSync(source, 'utf8')
        .replace(/,\s*url\([^)]*\.ttf\)\s*format\(["']truetype["']\)/g, '')
        .replace(/url\(["']?([^"')]+\.woff2)["']?\)/g, (_, link) => {
            const file = basename(link);
            copyFileSync(join(dirname(source), link), join(files, file));
            return `url(files/${file}?v=${version})`;
        });
}

// Google Fonts and config call these families by their plain names
const font = (name) => stylesheet(name, 'wght.css').replace(/(font-family: '[^']+) Variable'/g, "$1'");

const license = (name, file, as) => copyFileSync(join(packageDir(name), file), join(out, as));

rmSync(out, { recursive: true, force: true });
mkdirSync(files, { recursive: true });

const icons = '@fortawesome/fontawesome-free';
writeFileSync(join(out, 'base.css'), [
    font('@fontsource-variable/inter'),
    ...['fontawesome', 'solid', 'regular'].map((part) => stylesheet(icons, `css/${part}.min.css`)),
].join('\n'));
license('@fontsource-variable/inter', 'LICENSE', 'inter.LICENSE.txt');
license(icons, 'LICENSE.txt', 'fontawesome.LICENSE.txt');

// One stylesheet per script Inter does not cover, named after the family in LANGUAGE_FONTS (app/i18n.py)
const languageFonts = Object.keys(JSON.parse(readFileSync(join(root, 'package.json'), 'utf8')).devDependencies)
    .filter((name) => name.startsWith('@fontsource-variable/') && !name.endsWith('/inter'));
for (const name of languageFonts) {
    writeFileSync(join(out, `${basename(name)}.css`), font(name));
    license(name, 'LICENSE', `${basename(name)}.LICENSE.txt`);
}

copyFileSync(join(packageDir('htmx.org'), 'dist', 'htmx.min.js'), join(out, 'htmx.min.js'));
license('htmx.org', 'LICENSE', 'htmx.LICENSE.txt');

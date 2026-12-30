from flask import Blueprint, current_app, Response, jsonify
from flask_babel import gettext as _
from markupsafe import escape
import json
import os
import subprocess

from ..i18n import active_language
from ..models import db

# Single app-wide blueprint to preserve all existing URL paths and endpoint names
main_bp = Blueprint('main', __name__)


def json_error_response(log_message, *args):
    """Answer a failed JSON request with a generic message; the details go to the log, not to the browser."""
    db.session.rollback()
    current_app.logger.exception(log_message, *args)
    return jsonify({'ok': False, 'error': _('Something went wrong. Please try again.')}), 400


# Default SW cache version; can be overridden by env SW_CACHE_VERSION or git tag
DEFAULT_SW_CACHE_VERSION = "1"


@main_bp.route('/manifest.webmanifest')
def manifest_webmanifest():
    cfg = current_app.config.get('HOMEHUB_CONFIG', {})
    theme = cfg.get('theme', {})
    name = cfg.get('instance_name', 'HomeHub')
    short_name = (name[:12] + '…') if len(name) > 13 else name
    asset_url = current_app.jinja_env.globals['asset_url']

    def icon(file, sizes, type='image/png', purpose='any'):
        return {"src": asset_url(f'icons/{file}'), "type": type, "sizes": sizes, "purpose": purpose}

    manifest = {
        "name": name,
        "short_name": short_name,
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": theme.get('background_color', '#ffffff'),
        "theme_color": theme.get('primary_color', '#2563eb'),
        "icons": [
            icon('homehub-192.png', '192x192'),
            icon('homehub-512.png', '512x512'),
            icon('homehub.svg', 'any', type='image/svg+xml'),
            # Android cuts this one to the shape of its other icons, so it has more room around the house
            icon('homehub-maskable-512.png', '512x512', purpose='maskable'),
        ]
    }
    return Response(json.dumps(manifest), mimetype='application/manifest+json')


_sw_version_cache = []


def _sw_cache_version():
    """SW cache version: ENV first, then git tag, then constant. Computed once per process."""
    if _sw_version_cache:
        return _sw_version_cache[0]
    version = os.environ.get('SW_CACHE_VERSION')
    if not version:
        try:
            repo_root = os.path.abspath(os.path.join(current_app.root_path, '..'))
            res = subprocess.run(
                ['git', 'describe', '--tags', '--always'],
                cwd=repo_root,
                capture_output=True,
                text=True,
                timeout=1.5
            )
            if res.returncode == 0:
                version = (res.stdout or '').strip()
                if version.startswith('v'):
                    version = version[1:]
        except Exception:
            version = None
    _sw_version_cache.append(version or DEFAULT_SW_CACHE_VERSION)
    return _sw_version_cache[0]


# Static files the service worker keeps for offline use, as asset_url() names them
PRECACHED_ASSETS = ('vendor/base.css', 'output.css', 'js/base/page.js')


@main_bp.route('/sw.js')
def service_worker():
    try:
        # Offline-first SW with runtime caching and navigation fallback
        version = _sw_cache_version()
        # The language is part of the cache name so switching it drops pages cached in the old one
        language = active_language()
        offline_html = (
            f"<!DOCTYPE html><title>{escape(_('Offline'))}</title><h1>{escape(_('You are offline'))}</h1>"
            f"<p>{escape(_('This page is not available offline.'))}</p>"
        )

        # Precache the same versioned URLs the pages load (asset_url adds ?v=<mtime>). The cache name
        # follows the app version only: a rebuild of the same version keeps the cache, with the scripts
        # the browser stored along the way (sidebar, clock...), so the offline homepage stays complete
        asset_url = current_app.jinja_env.globals['asset_url']
        precache = ['/'] + [asset_url(name) for name in PRECACHED_ASSETS]
        sw_js = r"""
        const CACHE_NAME = 'homehub-v__VERSION__-__LANGUAGE__';
        const PRECACHE = __PRECACHE__;

        self.addEventListener('install', (event) => {
          event.waitUntil(
            caches.open(CACHE_NAME).then(cache => cache.addAll(PRECACHE)).then(() => self.skipWaiting())
          );
        });

        self.addEventListener('activate', (event) => {
          event.waitUntil(
            caches.keys().then(keys => Promise.all(keys.map(k => { if(k !== CACHE_NAME) return caches.delete(k); }))).then(() => self.clients.claim())
          );
        });

        self.addEventListener('fetch', (event) => {
          const req = event.request;
          const url = new URL(req.url);
          // Only handle GET
          if (req.method !== 'GET') return;

          // Bypass caching for dynamic API endpoints and htmx's page pieces to avoid stale data
          if (url.pathname.startsWith('/api/') || req.headers.has('HX-Request')) {
            event.respondWith(fetch(req));
            return;
          }

          // Navigation requests: try network, fallback to cache, then to '/'
          if (req.mode === 'navigate') {
            event.respondWith(
              fetch(req)
                .catch(() => caches.match(req))
                .then(res => res || caches.match('/'))
                .then(res => res || new Response(
                  __OFFLINE_HTML__,
                  { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }
                ))
            );
            return;
          }

          // Same-origin: stale-while-revalidate
          if (url.origin === location.origin) {
            event.respondWith(
              caches.match(req).then(cached => {
                const fetchPromise = fetch(req).then(networkRes => {
                  const clone = networkRes.clone();
                  caches.open(CACHE_NAME).then(cache => cache.put(req, clone));
                  return networkRes;
                }).catch(() => cached);
                return cached || fetchPromise;
              })
            );
          }
        });
        """.replace('__VERSION__', version).replace('__LANGUAGE__', language)
        sw_js = sw_js.replace('__PRECACHE__', json.dumps(precache))
        sw_js = sw_js.replace('__OFFLINE_HTML__', json.dumps(offline_html))

        resp = Response(sw_js, mimetype='application/javascript')
        # Ensure browsers always revalidate sw.js
        resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        return resp
    except Exception:
        current_app.logger.exception('Failed to generate service worker script')
        fallback = (
            "self.addEventListener('install',()=>self.skipWaiting());"
            "self.addEventListener('activate',e=>self.clients.claim());"
        )
        resp = Response(fallback, mimetype='application/javascript')
        resp.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        return resp

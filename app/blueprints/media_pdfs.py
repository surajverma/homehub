import os, re, secrets, shutil, subprocess
from flask_babel import gettext as _
from threading import Thread
from flask import render_template, request, send_from_directory, current_app, flash
from ..models import db, Media, PDF
from ..blueprints import main_bp
from ..clock import utcnow
from ..admin import can_modify
from ..pages import back_to, plain
from ..security import sanitize_text, is_url_safe_for_fetch
from werkzeug.utils import secure_filename
from ..storage import unique_name


BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
MEDIA_FOLDER = os.path.join(BASE_DIR, 'media')
PDF_FOLDER = os.path.join(BASE_DIR, 'pdfs')
# yt-dlp prints these when no supported-site extractor matches the link
UNSUPPORTED_MARKERS = ('Unsupported URL', 'No suitable extractor')
_site_extractors = []
BEST_FORMAT = 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best'
FORMATS = {
    'best': BEST_FORMAT,
    '1080': f'bestvideo[height<=1080]+bestaudio/best[height<=1080]/{BEST_FORMAT}',
    '720': f'bestvideo[height<=720]+bestaudio/best[height<=720]/{BEST_FORMAT}',
}


def is_supported_site(url: str) -> bool:
    """True when one of yt-dlp's site extractors handles the link (no network needed).

    The generic extractor is left out: it takes any URL and follows redirects, so a
    direct file or short link could reach other devices on the home network.
    """
    if not _site_extractors:
        from yt_dlp.extractor import gen_extractor_classes
        _site_extractors.extend(c for c in gen_extractor_classes() if c.ie_key() != 'Generic')
    return any(extractor.suitable(url) for extractor in _site_extractors)


@main_bp.route('/media', methods=['GET', 'POST'])
def media():
    if request.method == 'POST':
        # The link itself: sanitising writes "&" as "&amp;", which is another address
        url = plain(sanitize_text(request.form['url']))
        creator = sanitize_text(request.form['creator'])
        if not is_url_safe_for_fetch(url):
            flash(_('Invalid or disallowed URL. Only external http(s) URLs are allowed.'), 'error')
            return back_to('main.media')
        if not is_supported_site(url):
            flash(_('This site is not supported. For a direct file link, open it in your browser and save it from there.'), 'error')
            return back_to('main.media')
        fmt = sanitize_text(request.form.get('format', 'mp4'))
        base = f"media_{int(utcnow().timestamp())}"
        output_tmpl = os.path.join(MEDIA_FOLDER, base + ".%(ext)s")
        media_obj = Media(title=sanitize_text(url), url=sanitize_text(url), creator=creator, filepath='', status='pending')
        db.session.add(media_obj)
        db.session.commit()
        flash(_('Download started. It carries on when you leave this page.'), 'info')
        cmd = ["yt-dlp", "-o", output_tmpl]
        # yt-dlp's generic extractor downloads any URL and follows redirects past the address
        # check above, e.g. a short link pointing at the home network, so only supported sites are used
        cmd += ["--use-extractors", "default,-generic"]
        if fmt == 'mp3':
            cmd += ["-x", "--audio-format", "mp3"]
        else:
            fmt_string = FORMATS.get(request.form.get('quality'), BEST_FORMAT)
            cmd += ["-f", fmt_string, "--merge-output-format", "mp4"]
        cmd += [url]

        app_obj = current_app._get_current_object()

        def worker(app, mid: int, base_prefix: str, command: list):
            with app.app_context():
                m = db.session.get(Media, mid)
                try:
                    proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
                    last_percent = -1
                    unsupported = False
                    for line in proc.stdout:
                        if any(marker in line for marker in UNSUPPORTED_MARKERS):
                            unsupported = True
                        try:
                            m = db.session.get(Media, mid)
                            if not m:
                                continue
                            match = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
                            if match:
                                p = int(float(match.group(1)))
                                if p != last_percent and p % 5 == 0:
                                    m.progress = f"{p}%"
                                    db.session.commit()
                                    last_percent = p
                        except Exception:
                            pass
                    ret = proc.wait()
                    if ret != 0 and unsupported:
                        m.status = 'unsupported'
                        return
                    if ret != 0:
                        raise RuntimeError(f"yt-dlp exited with {ret}")
                    saved = None
                    for fname in os.listdir(MEDIA_FOLDER):
                        if fname.startswith(base_prefix):
                            saved = fname
                            break
                    m.filepath = saved or ''
                    m.status = 'done'
                except Exception:
                    m.status = 'error'
                finally:
                    m.progress = None
                    db.session.commit()

        Thread(target=worker, args=(app_obj, media_obj.id, base, cmd), daemon=True).start()
        return back_to('main.media')
    media_list = Media.query.order_by(Media.download_time.desc()).all()
    config = current_app.config['HOMEHUB_CONFIG']
    return render_template('media.html', media_list=media_list, config=config)


@main_bp.route('/media/<filename>')
def serve_media(filename):
    return send_from_directory(MEDIA_FOLDER, filename, as_attachment=True)


@main_bp.route('/media/preview/<filename>')
def preview_media(filename):
    """Serve media file for preview (inline) with security headers"""
    # Add security headers to prevent script execution
    from flask import make_response
    response = make_response(send_from_directory(MEDIA_FOLDER, filename, as_attachment=False))
    response.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; img-src 'self'; media-src 'self'"
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


@main_bp.route('/media/delete/<int:media_id>', methods=['POST'])
def delete_media(media_id):
    m = db.get_or_404(Media, media_id)
    user = sanitize_text(request.form['user'])
    if can_modify(user, m.creator):
        try:
            if m.filepath:
                base = m.filepath.rsplit('.', 1)[0]
                for fname in os.listdir(MEDIA_FOLDER):
                    if fname.startswith(base):
                        os.remove(os.path.join(MEDIA_FOLDER, fname))
        except Exception:
            pass
        db.session.delete(m)
        db.session.commit()
        flash(_('Download deleted.'), 'success')
    else:
        flash(_('Not allowed to delete download.'), 'error')
    return back_to('main.media')


@main_bp.route('/pdfs', methods=['GET', 'POST'])
def pdfs():
    if request.method == 'POST':
        pdf_file = request.files['pdf']
        creator = sanitize_text(request.form['creator'])
        filename = pdf_file.filename
        if not filename:
            return back_to('main.pdfs')
        # Only allow .pdf uploads
        if not filename.lower().endswith('.pdf'):
            flash(_('Only PDF files are allowed.'), 'error')
            return back_to('main.pdfs')
        # Normalize and secure the user-provided filename to avoid traversal or odd chars
        safe_name = secure_filename(os.path.basename(filename))
        if not safe_name:
            flash(_('Invalid filename.'), 'error')
            return back_to('main.pdfs')
        # The upload is only needed while it is being compressed, so it gets a throwaway name
        input_path = os.path.join(PDF_FOLDER, f"upload_{secrets.token_hex(8)}.pdf")
        pdf_file.save(input_path)
        # Compressing another PDF with the same name must not replace the earlier result
        compressed_path = unique_name(PDF_FOLDER, f"compressed_{safe_name}")
        output_path = os.path.join(PDF_FOLDER, compressed_path)
        try:
            try:
                gs_cmd = [
                    'gs', '-sDEVICE=pdfwrite', '-dCompatibilityLevel=1.4',
                    '-dPDFSETTINGS=/ebook', '-dNOPAUSE', '-dQUIET', '-dBATCH',
                    f'-sOutputFile={output_path}', input_path
                ]
                subprocess.run(gs_cmd, check=True)
            except Exception:
                shutil.copy(input_path, output_path)
        finally:
            try:
                os.remove(input_path)
            except OSError:
                pass
        pdf_obj = PDF(filename=safe_name, creator=creator, compressed_path=compressed_path)
        db.session.add(pdf_obj)
        db.session.commit()
        flash(_('PDF compressed.'), 'success')
        return back_to('main.pdfs')
    pdfs = PDF.query.order_by(PDF.upload_time.desc()).all()
    config = current_app.config['HOMEHUB_CONFIG']
    return render_template('pdfs.html', pdfs=pdfs, config=config)


@main_bp.route('/pdfs/<filename>')
def serve_pdf(filename):
    row = PDF.query.filter_by(compressed_path=filename).first()
    return send_from_directory(PDF_FOLDER, filename, as_attachment=True,
                               download_name=f"compressed_{row.filename}" if row and row.filename else None)


@main_bp.route('/pdfs/preview/<filename>')
def preview_pdf(filename):
    """Serve PDF file for preview (inline) with security headers"""
    from flask import make_response
    response = make_response(send_from_directory(PDF_FOLDER, filename, as_attachment=False))
    response.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'"
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


@main_bp.route('/pdfs/delete/<int:pdf_id>', methods=['POST'])
def delete_pdf(pdf_id):
    p = db.get_or_404(PDF, pdf_id)
    user = sanitize_text(request.form['user'])
    if can_modify(user, p.creator):
        try:
            if p.compressed_path:
                os.remove(os.path.join(PDF_FOLDER, p.compressed_path))
        except Exception:
            pass
        # Older uploads also left the uncompressed original behind; remove it unless
        # that name is another row's compressed file
        try:
            original = secure_filename(p.filename or '')
            if original and not PDF.query.filter(PDF.compressed_path == original, PDF.id != p.id).first():
                os.remove(os.path.join(PDF_FOLDER, original))
        except Exception:
            pass
        db.session.delete(p)
        db.session.commit()
        flash(_('PDF deleted.'), 'success')
    else:
        flash(_('Not allowed to delete PDF.'), 'error')
    return back_to('main.pdfs')

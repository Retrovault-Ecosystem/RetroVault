"""One private, user-operated EmuMovies download. Runs apart from Qt.

Invoked by RetroVault with the distribution Python + WebKitGTK. No JavaScript
injection, form handling, web scraping, credential interchange or persistent
browser profile. A successful transfer yields only two files in a private
directory: the chosen media and its original display name.
"""
from pathlib import Path
import os
import shutil
import stat
import sys
from urllib.parse import urlsplit

LOGIN = 'https://emumovies.com/login/'
MAX_FILE = 4 * 1024**3
RESERVE = 256 * 1024**2
FORMATS = {'.7z', '.zip', '.rar', '.jpg', '.jpeg', '.png', '.webp', '.mp4'}


def approved(url, *, download=False):
    if not isinstance(url, str) or '\\' in url or not url.isprintable():
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = parts.netloc.lower()
    return (parts.scheme == 'https'
            and (host in ('emumovies.com', 'www.emumovies.com')
                 or (download and host.endswith('.emumovies.com') and
                     all(part and part.replace('-', '').isalnum() and part.isascii()
                         for part in host.split('.')))))


def allowed(name, size, free):
    return (isinstance(name, str) and name.isprintable() and len(name.encode()) <= 255
            and not any(c in name for c in '/\\:') and Path(name).suffix.lower() in FORMATS
            and 0 <= size <= MAX_FILE and max(size, 1) + RESERVE <= free)


class Session:
    def __init__(self, url, directory):
        self.category = url
        self.directory = directory
        self.path = directory / 'media'
        self.current = self.name = None
        self.limit = 0
        self.result = 1
        self.window = Gtk.Window(title='RetroVault  ·  EmuMovies')
        self.window.set_default_size(1010, 720)
        self.window.connect('delete-event', self.stop)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        tools = Gtk.Box(spacing=9, margin=10)
        self.window.add(box)
        box.pack_start(tools, False, False, 0)
        context = WebKit2.WebContext.new_ephemeral()
        context.set_sandbox_enabled(True)
        if not context.is_ephemeral() or not context.get_sandbox_enabled():
            raise RuntimeError('Private web view unavailable')
        context.get_website_data_manager().set_tls_errors_policy(WebKit2.TLSErrorsPolicy.FAIL)
        context.connect('download-started', self.started)
        self.view = WebKit2.WebView.new_with_context(context)
        self.view.get_settings().set_enable_developer_extras(False)
        self.view.get_settings().set_enable_fullscreen(False)
        self.view.get_settings().set_javascript_can_open_windows_automatically(False)
        self.view.get_settings().set_allow_file_access_from_file_urls(False)
        self.view.get_settings().set_enable_write_console_messages_to_stdout(False)
        self.view.connect('decide-policy', self.policy)
        self.view.connect('permission-request', self.deny)
        self.view.connect('run-file-chooser', self.deny)
        self.view.connect('context-menu', lambda *_: True)
        self.view.connect('load-failed', self.failed_page)
        self.view.connect('web-process-terminated', lambda *_: self.finish(2))
        for title, slot in (('Back', self.view.go_back), ('Sign in', lambda: self.view.load_uri(LOGIN)),
                            ('Browse selected media', lambda: self.view.load_uri(self.category))):
            button = Gtk.Button(label=title)
            button.connect('clicked', lambda _, fn=slot: fn())
            tools.pack_start(button, False, False, 0)
        tools.pack_start(Gtk.Label(label='https://emumovies.com  ·  Private'), True, True, 0)
        close = Gtk.Button(label='Cancel')
        close.connect('clicked', self.stop)
        tools.pack_end(close, False, False, 0)
        self.info = Gtk.Label(label='Sign in here, then click Browse selected media. Choose a file on EmuMovies.')
        self.info.set_line_wrap(True)
        box.pack_start(self.info, False, False, 0)
        self.progress = Gtk.ProgressBar()
        box.pack_start(self.progress, False, False, 0)
        box.pack_start(self.view, True, True, 0)
        self.window.show_all()
        self.view.load_uri(LOGIN)

    @staticmethod
    def deny(_, request):
        if hasattr(request, 'deny'):
            request.deny()
        else:
            request.cancel()
        return True

    def policy(self, _, decision, kind):
        try:
            if kind == WebKit2.PolicyDecisionType.RESPONSE:
                uri = decision.get_response().get_uri()
                if approved(uri):
                    return False  # WebKit handles attachments and ordinary pages.
                if approved(uri, download=True) and not decision.is_mime_type_supported():
                    decision.download()
                    return True
            else:
                action = decision.get_navigation_action()
                uri = action.get_request().get_uri()
                if approved(uri):
                    if kind != WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
                        return False
                    if action.is_user_gesture():
                        self.view.load_uri(uri)
                    decision.ignore()
                    return True
        except Exception:
            pass
        decision.ignore()
        self.info.set_text('This window stays on EmuMovies. For other sites, use your regular browser.')
        return True

    def failed_page(self, *args):
        if not self.current:
            self.info.set_text('If the page did not open, use your browser and then Choose local file in RetroVault.')
        return True

    def started(self, _, download):
        if self.current is not None or self.name or self.result == 0:
            download.cancel()
            return
        self.current = download
        download.connect('decide-destination', self.destination)
        download.connect('received-data', self.received)
        download.connect('failed', lambda *_: self.finish(2))
        download.connect('finished', self.finished)

    def destination(self, download, filename):
        try:
            response = download.get_response()
            size = response.get_content_length()
            if (download is not self.current or not approved(response.get_uri(), download=True)
                    or response.get_status_code() != 200
                    or not allowed(filename, size, shutil.disk_usage(self.directory).free)):
                raise ValueError
            self.limit = size
            self.name = filename
            size_note = f'{size/1024**2:,.1f} MB' if size else 'Size unknown, up to 4 GB'
            self.confirm = Gtk.MessageDialog(transient_for=self.window, modal=True,
                                             message_type=Gtk.MessageType.QUESTION,
                                             buttons=Gtk.ButtonsType.CANCEL,
                                             text='Bring this file into RetroVault?')
            self.confirm.format_secondary_text(filename + '\n' + size_note +
                                               '\nYou can review its contents before adding anything.')
            self.confirm.add_button('Download', Gtk.ResponseType.OK)
            self.confirm.connect('response', self.answer)
            self.confirm.show_all()
        except Exception:
            self.finish(3)
        return True  # Always claim the destination. Never write to the default Downloads folder.

    def answer(self, prompt, answer):
        prompt.destroy()
        if answer != Gtk.ResponseType.OK:
            self.stop()
            return
        try:
            self.current.set_allow_overwrite(False)
            self.current.set_destination(self.path.as_uri())
            self.info.set_text('Downloading your selection…')
        except Exception:
            self.finish(2)

    def received(self, download, _):
        try:
            count = download.get_received_data_length()
            if count > (self.limit or MAX_FILE) or shutil.disk_usage(self.directory).free < RESERVE:
                self.finish(3)
            elif self.limit:
                self.progress.set_fraction(count / self.limit)
            else:
                self.progress.pulse()
        except OSError:
            self.finish(2)

    def finished(self, download):
        if self.current is not download:
            return
        self.current = None
        try:
            info = self.path.lstat()
            if (not self.name or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or not 0 < info.st_size <= MAX_FILE
                    or info.st_size != download.get_received_data_length()
                    or (self.limit and self.limit != info.st_size)):
                raise ValueError
            with (self.directory / 'name').open('xb') as output:
                output.write(self.name.encode('utf-8'))
        except (OSError, ValueError):
            self.finish(2)
        else:
            self.finish(0)

    def stop(self, *_):
        self.finish(1)
        return True

    def finish(self, code):
        if getattr(self, 'done', False):
            return
        self.done = True
        self.result = code
        pending, self.current = self.current, None
        if pending:
            pending.cancel()
        Gtk.main_quit()


def main(url, folder):
    global Gtk, WebKit2
    directory = Path(folder)
    info = directory.lstat()
    if (not approved(url) or not url.startswith('https://emumovies.com/files/')
            or not directory.is_absolute() or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & 0o077 or any(directory.iterdir())):
        return 2
    import gi
    gi.require_version('Gtk', '3.0')
    gi.require_version('WebKit2', '4.1')
    from gi.repository import Gtk, WebKit2
    if not Gtk.init_check()[0] or (WebKit2.get_major_version(), WebKit2.get_minor_version()) < (2, 40):
        return 4
    session = Session(url, directory)
    Gtk.main()
    return session.result


if __name__ == '__main__':
    try:
        os.umask(0o077)
        sys.exit(main(*sys.argv[1:]))
    except Exception:
        # Even a redirect URL can contain account data. Never print exceptions.
        sys.exit(4)

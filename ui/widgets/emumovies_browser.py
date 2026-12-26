"""Private, user-operated EmuMovies transfers. Runs apart from Qt.

Invoked by RetroVault with the distribution Python + WebKitGTK. No JavaScript
injection, form handling, web scraping, credential interchange or persistent
browser profile. A successful transfer yields only two files in a private
directory: the chosen media and its original display name.
"""
from pathlib import Path
import os
import re
import shutil
import stat
import sys
from urllib.parse import urlsplit

LOGIN = 'https://emumovies.com/login/'
MAX_FILE = 4 * 1024**3
RESERVE = 256 * 1024**2
FORMATS = {'.7z', '.zip', '.rar', '.jpg', '.jpeg', '.png', '.webp', '.mp4'}
COLLECTION = re.compile(r'https://emumovies\.com/files/file/([1-9][0-9]{0,8})-[a-z0-9-]{1,160}/')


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
    queue = False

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
        tools = self.tools = Gtk.Box(spacing=9, margin=10)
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
                            ('Browse selected media', self.browse)):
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

    def browse(self):
        self.view.load_uri(self.category)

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

    def failed_page(self, _view, _event, _uri, error):
        # An attachment stops page navigation. This can arrive immediately
        # before OR after download-started, and is not a failed page.
        if error.matches(WebKit2.policy_error_quark(),
                         WebKit2.PolicyError.FRAME_LOAD_INTERRUPTED_BY_POLICY_CHANGE):
            return True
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
            if self.queue:
                # The member already selected the collection in RetroVault and
                # clicked the site's own Download button for that exact pack.
                self.receive()
                return True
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
        self.receive()

    def receive(self):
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
            self.delivered()

    def delivered(self):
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


def is_collection(url, expected):
    """Permit queue handoff only from the selected, visible official file page."""
    if not approved(url) or not (match := COLLECTION.fullmatch(expected)):
        return False
    path = urlsplit(url).path
    return bool(re.fullmatch(r'/files/file/' + match[1] + r'-[a-z0-9-]+/?', path))


class Collections(Session):
    """One ephemeral context. The pipe carries only pack routes and fixed events."""

    queue = True

    def __init__(self, url, directory):
        self.document = self.transfer = None
        super().__init__(url, directory)
        self.view.connect('load-changed', self.page_changed)
        self.base = directory
        self.sequence = 0
        self.state = 'login'
        self.command = bytearray()
        self.info.set_text('Sign in on EmuMovies, then choose Continue to Media Studio. '
                           'Closing the session clears website data.')
        self.proceed = Gtk.Button(label='Continue to Media Studio')
        self.proceed.connect('clicked', self.resume)
        self.tools.pack_start(self.proceed, False, False, 0)
        self.proceed.show()
        os.set_blocking(0, False)
        GLib.io_add_watch(0, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.receive_command)

    def notify(self, status):
        self.document = self.transfer = None
        self.window.hide()
        self.state = 'idle'
        print(status, flush=True)

    def resume(self, *_):
        if self.current:
            return
        if self.state == 'login':
            self.notify('READY')
        elif self.state == 'pack':
            self.notify(f'SKIP {self.sequence}')

    def receive_command(self, _, condition):
        try:
            if condition & (GLib.IO_HUP | GLib.IO_ERR):
                self.stop()
                return False
            raw = os.read(0, 512)
            self.command.extend(raw)
            if not raw or len(self.command) > 384 or self.state != 'idle':
                raise ValueError
            if b'\n' not in self.command:
                return True
            url = self.command.decode('ascii').removesuffix('\n')
            self.command.clear()
            if not COLLECTION.fullmatch(url):
                raise ValueError
            self.sequence += 1
            self.category = url
            self.directory = self.base / str(self.sequence)
            self.directory.mkdir(mode=0o700)
            self.path = self.directory / 'media'
            self.name = None
            self.limit = 0
            self.progress.set_fraction(0)
            self.state = 'pack'
            self.proceed.set_label('Skip pack')
            self.proceed.set_sensitive(True)
            self.info.set_text('Choose Download on this EmuMovies page. Only matching files will be added.')
            self.window.present()
            self.browse()
            return True
        except (ValueError, OSError):
            self.finish(2)
            return False

    def page_changed(self, view, event):
        # get_uri() can temporarily show the next request before it becomes a
        # document. Only a committed main page can identify this collection.
        if event == WebKit2.LoadEvent.COMMITTED:
            self.transfer = None
            self.document = (self.sequence if self.state == 'pack'
                             and is_collection(view.get_uri(), self.category) else None)

    def policy(self, view, decision, kind):
        if (kind == WebKit2.PolicyDecisionType.RESPONSE and self.document is not None
                and decision.is_main_frame_main_resource()):
            uri = decision.get_response().get_uri()
            self.transfer = uri if approved(uri, download=True) else None
        return super().policy(view, decision, kind)

    def _requested(self, download):
        if (self.state != 'pack' or self.document != self.sequence
                or download.get_web_view() is not self.view):
            return False
        request = download.get_request().get_uri()
        if not approved(request, download=True):
            return False
        if urlsplit(request).path.startswith('/files/file/') and not is_collection(request, self.category):
            return False
        # WebKit restores the page address on either side of download-started.
        # In the early order require the exact main response and download URL.
        current = self.view.get_uri()
        return is_collection(current, self.category) or current == self.transfer == request

    def started(self, context, download):
        if not self._requested(download):
            download.cancel()
            self.info.set_text('Choose Browse selected media to return to the requested pack.')
            return
        self.transfer = None
        self.proceed.set_sensitive(False)
        super().started(context, download)

    def delivered(self):
        self.notify(f'FILE {self.sequence}')


def main(url, folder, mode='one'):
    global GLib, Gtk, WebKit2
    directory = Path(folder)
    info = directory.lstat()
    if (mode not in ('one', 'collections') or not approved(url) or not url.startswith('https://emumovies.com/files/')
            or not directory.is_absolute() or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or info.st_mode & 0o077 or any(directory.iterdir())):
        return 2
    import gi
    gi.require_version('Gtk', '3.0')
    gi.require_version('WebKit2', '4.1')
    from gi.repository import GLib, Gtk, WebKit2
    if not Gtk.init_check()[0] or (WebKit2.get_major_version(), WebKit2.get_minor_version()) < (2, 40):
        return 4
    session = (Collections if mode == 'collections' else Session)(url, directory)
    Gtk.main()
    return session.result


if __name__ == '__main__':
    try:
        os.umask(0o077)
        sys.exit(main(*sys.argv[1:]))
    except Exception:
        # Even a redirect URL can contain account data. Never print exceptions.
        sys.exit(4)

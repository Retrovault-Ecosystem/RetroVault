"""Bounded HTTPS for user-selected media. Run exclusively on a background thread."""
from time import monotonic
from urllib.parse import urlsplit
import re

from PyQt6.QtCore import QEventLoop, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from services.artwork.catalog import MissingMedia, Stopped


def request_for(url, validator=''):
    address = urlsplit(url)
    if (address.scheme != 'https' or address.netloc not in
            ('raw.githubusercontent.com', 'api.github.com', 'images.launchbox-app.com')
            or address.query or address.fragment or not url.isascii()
            or len(url) > 2048 or not url.isprintable()
            or '\\' in url or '..' in address.path.split('/')):
        raise ValueError('Choose a picture from the built-in catalog.')
    target = QUrl.fromEncoded(url.encode('ascii'), QUrl.ParsingMode.StrictMode)
    if not target.isValid() or target.host() != address.netloc:
        raise ValueError('Invalid media address.')
    request = QNetworkRequest(target)
    request.setRawHeader(b'Accept', b'*/*')
    request.setRawHeader(b'User-Agent', b'RetroVault-Media/1')
    request.setRawHeader(b'Accept-Encoding', b'identity')
    if validator:
        if not re.fullmatch(r'(?:W/)?"[\x21\x23-\x7e]{1,154}"', validator):
            raise ValueError('Invalid cached validator.')
        request.setRawHeader(b'If-None-Match', validator.encode('ascii'))
    request.setTransferTimeout(12000)
    attrs = QNetworkRequest.Attribute
    request.setAttribute(attrs.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    for item in (attrs.CookieLoadControlAttribute, attrs.CookieSaveControlAttribute,
                 attrs.AuthenticationReuseAttribute):
        request.setAttribute(item, QNetworkRequest.LoadControl.Manual)
    return request


class Fetch:
    """One in-flight object, no redirects, credentials, web views or silent retries."""

    def __init__(self, interrupted):
        self.interrupted = interrupted
        self.manager = None
        self.next_request = 0

    def __call__(self, url, limit, validator=''):
        if not 0 < limit <= 24 * 1024 * 1024:
            raise ValueError('Invalid download size.')
        request = request_for(url, validator)
        while self.next_request > monotonic() and not self.interrupted():
            QThread.msleep(40)
        if self.interrupted():
            raise Stopped('Cancelled.')
        if self.manager is None:
            self.manager = QNetworkAccessManager()
        self.next_request = monotonic() + .32
        loop = QEventLoop()
        deadline = monotonic() + 30
        tick = QTimer()
        reply = self.manager.get(request)
        reply.setReadBufferSize(65536)
        contents = bytearray()
        issue = []

        def drain():
            if issue:
                return
            while reply.bytesAvailable():
                block = reply.read(min(65536, limit + 1 - len(contents)))
                if not block:
                    break
                contents.extend(block)
                if len(contents) > limit:
                    issue.append('Download exceeded the size limit.')
                    loop.quit()
                    break

        def watch():
            if self.interrupted() or monotonic() >= deadline:
                issue.append('Cancelled.' if self.interrupted() else 'The media provider timed out.')
                loop.quit()

        tick.timeout.connect(watch)
        reply.readyRead.connect(drain)
        reply.finished.connect(loop.quit)
        tick.start(80)
        try:
            if not reply.isFinished():
                loop.exec()
            drain()
            watch()
            if issue:
                raise Stopped(issue[0])
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if reply.url() != request.url():
                raise Stopped('Media address changed. Download stopped.')
            if status in (403, 429):
                raise Stopped('The provider is limiting requests. Try again later.')
            if status == 304 and validator and not contents and reply.error() == QNetworkReply.NetworkError.NoError:
                return None, validator
            if status in (404, 410):
                raise MissingMedia('The selected item is no longer available.')
            if status != 200 or reply.error() != QNetworkReply.NetworkError.NoError:
                raise Stopped('Could not reach the media provider. Your local files are safe.')
            size = bytes(reply.rawHeader(b'Content-Length'))
            if size and (not size.isdigit() or len(size) > 10 or int(size) != len(contents)):
                raise ValueError('Incomplete media download.')
            etag = bytes(reply.rawHeader(b'ETag'))
            tag = (etag.decode('ascii') if re.fullmatch(rb'(?:W/)?"[\x21\x23-\x7e]{1,154}"', etag) else '')
            return bytes(contents), tag
        finally:
            tick.stop()
            if not reply.isFinished():
                reply.abort()
            reply.deleteLater()


class MediaThread(QThread):
    """Keep even DNS, metadata reads, decoding and publication off the GUI thread."""
    progress = pyqtSignal(str, int, int)
    saved = pyqtSignal(str, object, str)

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.result = None
        self.problem = ''

    def run(self):
        fetch = Fetch(self.isInterruptionRequested)
        try:
            self.result = self.task(fetch, self)
        except Exception as exc:
            self.problem = str(exc) or 'The media transfer stopped.'
        finally:
            # Dispose the manager and its sockets on their owning thread.
            fetch.manager = None

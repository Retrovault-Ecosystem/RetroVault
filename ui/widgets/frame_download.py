"""A single user-requested picture, kept in memory until approved for use."""
from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from services.media_paks import PICTURES


class FrameDownload(QObject):
    """No redirects, local URLs, credentials, partial files or automatic retries."""

    ready = pyqtSignal(bytes)
    failed = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self._manager = None
        self._reply = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timeout)

    def start(self, console, style):
        if self._reply is not None:
            return
        picture = PICTURES[console][style]
        request = QNetworkRequest(QUrl(picture.url))
        request.setRawHeader(b'Accept', b'image/png')
        request.setRawHeader(b'Accept-Encoding', b'identity')
        request.setTransferTimeout(15000)
        attrs = QNetworkRequest.Attribute
        request.setAttribute(attrs.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        for attribute in (attrs.AuthenticationReuseAttribute, attrs.CookieLoadControlAttribute,
                          attrs.CookieSaveControlAttribute):
            request.setAttribute(attribute, QNetworkRequest.LoadControl.Manual)
        if self._manager is None:
            self._manager = QNetworkAccessManager(self)
        self._picture = picture
        self._data = bytearray()
        reply = self._reply = self._manager.get(request)
        reply.setReadBufferSize(65536)
        reply.readyRead.connect(self._read)
        reply.finished.connect(self._finished)
        self._timer.start(25000)
        if reply.isFinished():
            self._finished()

    def _timeout(self):
        if self.cancel():
            self.failed.emit('Download timed out. Your current frame is unchanged.')

    def cancel(self):
        reply = self._reply
        if reply is None:
            return False
        self._reply = None
        self._timer.stop()
        self._data.clear()
        if not reply.isFinished():
            reply.abort()
        reply.deleteLater()
        return True

    def _read(self):
        reply = self._reply
        if reply is None or (self.sender() is not None and self.sender() is not reply):
            return
        self._data.extend(reply.read(self._picture.size - len(self._data) + 1))
        if len(self._data) > self._picture.size:
            self.cancel()
            self.failed.emit('The file is larger than expected. Nothing was saved.')

    def _finished(self):
        reply = self._reply
        if reply is None or (self.sender() is not None and self.sender() is not reply):
            return
        if (reply.error() != QNetworkReply.NetworkError.NoError
                or reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 200
                or reply.url() != QUrl(self._picture.url)
                or bytes(reply.rawHeader(b'Content-Type')).lower().split(b';')[0].strip() != b'image/png'):
            self.cancel()
            self.failed.emit('Could not get this picture from GitHub. Check your connection or use an included frame.')
            return
        self._read()
        if self._reply is None:
            return
        data = bytes(self._data)
        self.cancel()
        try:
            self._picture.check(data)
        except ValueError as exc:
            self.failed.emit(str(exc))
            return
        self.ready.emit(data)

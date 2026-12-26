"""Library Play starts first-use setup. Browsing cannot start a transfer."""

from functools import partial

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtNetwork import (
    QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest, QSsl,
    QSslCertificate, QSslKey, QSslSocket,
)
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QLabel, QMessageBox, QProgressBar, QVBoxLayout,
)

from services.emulators import on_demand
from services.emulators.models import DIRECT


class _Cancelled(InterruptedError):
    pass


def _private_connection(request, connection):
    """Scope private trust and client authentication to this loopback request."""
    address = request.url()
    if (address.host() != '127.0.0.1' or address.port() != connection.port
            or not address.toString().startswith(connection.base + '/')):
        raise ValueError('The private core connection cannot be used at this address.')
    server, client, key = connection.credentials()
    peer = QSslCertificate(server)
    identity = QSslCertificate(client)
    secret = QSslKey(key, QSsl.KeyAlgorithm.Rsa)
    if peer.isNull() or identity.isNull() or secret.isNull():
        raise ValueError('Repair the private core connection before downloading.')
    tls = request.sslConfiguration()
    tls.setProtocol(QSsl.SslProtocol.TlsV1_3OrLater)
    tls.setPeerVerifyMode(QSslSocket.PeerVerifyMode.VerifyPeer)
    tls.setCaCertificates([peer])
    tls.setLocalCertificate(identity)
    tls.setPrivateKey(secret)
    request.setSslConfiguration(tls)
    return peer


def _transfer(parent, title, url, limit, stream, *, connection=None):
    """Cancelable, single-origin HTTPS with bounded memory and wall time."""
    address = QUrl(url, QUrl.ParsingMode.StrictMode)
    if (not address.isValid() or address.scheme() != 'https' or not address.host()
            or address.userInfo() or address.hasFragment() or address.hasQuery()):
        raise ValueError('This download needs a secure address.')
    request = QNetworkRequest(address)
    request.setRawHeader(b'Accept-Encoding', b'identity')
    request.setRawHeader(b'User-Agent', b'RetroVault/CoreManager')
    attr = QNetworkRequest.Attribute
    request.setAttribute(attr.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    for item in (attr.CookieLoadControlAttribute, attr.CookieSaveControlAttribute, attr.AuthenticationReuseAttribute):
        request.setAttribute(item, QNetworkRequest.LoadControl.Manual)
    request.setTransferTimeout(15000)
    pinned_peer = _private_connection(request, connection) if connection else None
    dialog = QDialog(parent)
    dialog.setWindowTitle('RetroVault · Core Manager')
    dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
    layout = QVBoxLayout(dialog)
    label = QLabel(('Checking the signature for ' if url.endswith('.sig') else 'Downloading ') + title)
    label.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(label)
    bar = QProgressBar()
    bar.setMinimumWidth(320)
    bar.setRange(0, 0)
    layout.addWidget(bar)
    controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    controls.rejected.connect(dialog.reject)
    layout.addWidget(controls)
    network = QNetworkAccessManager(dialog)
    if connection:
        network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
    reply = network.get(request)
    reply.setReadBufferSize(256 * 1024)
    clock = QTimer(dialog)
    clock.setSingleShot(True)
    received = 0
    failure = ''

    def fail(message):
        nonlocal failure
        if not failure:
            failure = message
            dialog.reject()

    def drain():
        nonlocal received
        if failure:
            return
        if pinned_peer is not None and reply.sslConfiguration().peerCertificate() != pinned_peer:
            fail('Could not confirm the private core server.')
            return
        if reply.attribute(attr.HttpStatusCodeAttribute) != 200:
            fail('The download server did not return the requested file.')
            return
        if bytes(reply.rawHeader(b'Content-Encoding')).lower() not in (b'', b'identity'):
            fail('Unexpected encoding from the download server.')
            return
        total = bytes(reply.rawHeader(b'Content-Length'))
        if total and (not total.isdigit() or len(total) > 12 or int(total) > limit):
            fail('The download exceeds the allowed size.')
            return
        while reply.bytesAvailable():
            block = bytes(reply.read(65536))
            if not block or received + len(block) > limit:
                fail('Incomplete or oversized download.')
                return
            try:
                if stream.write(block) != len(block):
                    raise OSError('Short write.')
            except (OSError, ValueError) as error:
                fail(f'Could not save the download. {error}')
                return
            received += len(block)
            if total:
                bar.setRange(0, int(total))
                bar.setValue(received)

    def finished():
        if failure:
            return
        if connection and reply.attribute(attr.HttpStatusCodeAttribute) == 503:
            fail('Your private source could not verify this core. Nothing was installed.')
            return
        if reply.error() != QNetworkReply.NetworkError.NoError:
            if connection:
                fail('The private core is unavailable. Check your private source or import the verified file.')
            else:
                fail('Download failed. ' + reply.errorString())
            return
        drain()
        length = bytes(reply.rawHeader(b'Content-Length'))
        if not failure:
            if not received or (length and received != int(length)):
                fail('The transfer ended early.')
            else:
                dialog.accept()

    clock.timeout.connect(lambda: fail('Download timed out.'))
    reply.readyRead.connect(drain)
    reply.finished.connect(finished)
    clock.start(120_000)
    if reply.isFinished():
        QTimer.singleShot(0, finished)
    try:
        decision = dialog.exec()
        if failure:
            raise ValueError(failure)
        if decision != QDialog.DialogCode.Accepted or not reply.isFinished():
            raise _Cancelled()
    finally:
        clock.stop()
        reply.readyRead.disconnect(drain)
        reply.finished.disconnect(finished)
        if not reply.isFinished():
            reply.abort()
        dialog.deleteLater()


def _confirm(parent, offer, player, chosen, play, select_for):
    """Core Manager and permanent player changes still require an explicit choice."""
    action = 'Install' if offer.local or chosen else 'Download'
    if offer.local:
        detail = 'A matching build is already on this computer. No download is needed.'
    elif chosen:
        detail = 'RetroVault will check the file you selected before installing it.'
    elif offer.connection:
        detail = 'Download one verified core from your private source on this computer. No game files are included.'
    else:
        detail = f'This downloads an emulator core from {QUrl(offer.url).host()}. It does not download any games.'
    if offer.size:
        detail += f' The core is {offer.size / 1048576:.1f} MB.'
    if select_for:
        detail += f'\n\nThis sets Managed Libretro as the player for {select_for} only.'
    box = QMessageBox(parent)
    box.setWindowTitle('RetroVault · Core Manager')
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(f'{action} {offer.name} for {player}?')
    box.setInformativeText(detail + '\n\nThis copy will be verified and kept for future games.'
                           + (' Your game will start after installation.' if play else ' Your player settings stay the same.'))
    box.setDetailedText(offer.filename + '\n' + (str(offer.local or chosen) if offer.local or chosen else offer.url))
    button = box.addButton(action + (' && Play' if play else ''), QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    return box.clickedButton() is button


def request(parent, offer, session, check, *, play=True, select_for=''):
    """Play requests the selected player's recommended core for this edition only."""
    player = 'Managed Libretro' if offer.player == DIRECT else 'RetroArch'
    check()
    chosen = None
    if not (offer.local or offer.url):
        chosen, _ = QFileDialog.getOpenFileName(
            parent, f'Choose the verified {offer.name} core for {player}', '', offer.filename)
        if not chosen:
            return False
    if (not play or select_for) and not _confirm(parent, offer, player, chosen, play, select_for):
        return False
    transfer = partial(_transfer, parent, offer.name)
    if offer.connection:
        transfer = partial(transfer, connection=offer.connection)
    try:
        on_demand.install(offer, session, transfer, check=check, chosen=chosen)
    except _Cancelled:
        return False
    return True

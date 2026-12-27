"""Per-user GUI single-instance lock and activation message."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QStandardPaths, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class SingleInstanceGuard(QObject):
    """Keep one GUI process per user and ask it to show its main window."""

    activate_requested = Signal()

    def __init__(self, application_name: str, runtime_directory: Path | None = None) -> None:
        super().__init__()
        if runtime_directory is None:
            runtime_path = QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.RuntimeLocation
            )
            if not runtime_path:
                runtime_path = QStandardPaths.writableLocation(
                    QStandardPaths.StandardLocation.AppLocalDataLocation
                )
            if not runtime_path:
                runtime_path = str(Path.home() / ".cache" / "softether-gui")
            runtime_dir = Path(runtime_path)
        else:
            runtime_dir = runtime_directory
        runtime_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        instance_key = f"{application_name}-{os.getuid()}"
        self.socket_path = runtime_dir / f"{instance_key}.sock"
        self.lock = QLockFile(str(runtime_dir / f"{instance_key}.lock"))
        self.lock.setStaleLockTime(1000)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._accept_activation)
        self._primary = False

    def start(self) -> bool:
        """Return true for the primary instance, false after activating it."""
        if self.lock.tryLock(0):
            self._primary = True
            QLocalServer.removeServer(str(self.socket_path))
            if not self.server.listen(str(self.socket_path)):
                detail = self.server.errorString()
                self.lock.unlock()
                self._primary = False
                raise RuntimeError(f"Could not open the GUI activation socket: {detail}")
            return True

        client = QLocalSocket(self)
        for _attempt in range(20):
            client.connectToServer(str(self.socket_path))
            if client.waitForConnected(100):
                client.write(b"activate\n")
                client.waitForBytesWritten(500)
                client.disconnectFromServer()
                return False
            client.abort()
            time.sleep(0.05)
        raise RuntimeError("Another GUI instance is running, but could not be activated.")

    def _accept_activation(self) -> None:
        while self.server.hasPendingConnections():
            client = self.server.nextPendingConnection()
            if client is None:
                continue
            client.readyRead.connect(lambda socket=client: self._read_activation(socket))
            client.disconnected.connect(client.deleteLater)
            if client.bytesAvailable():
                self._read_activation(client)

    def _read_activation(self, client: QLocalSocket) -> None:
        payload = client.readAll().data()
        if b"activate" in payload:
            self.activate_requested.emit()
        if client.state() == QLocalSocket.LocalSocketState.ConnectedState:
            client.disconnectFromServer()

    def close(self) -> None:
        """Release the local socket and process lock during GUI shutdown."""
        if self.server.isListening():
            self.server.close()
        if self._primary:
            QLocalServer.removeServer(str(self.socket_path))
            self.lock.unlock()
            self._primary = False

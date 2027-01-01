"""User-facing confirmation and error dialogs for VPN connection actions."""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QMessageBox, QWidget

from catalog import Server


class ConnectionPrompts(QObject):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._parent = parent

    def confirm_refresh_unlisted(self, server: Server) -> bool:
        prompt = QMessageBox(self._parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setWindowTitle(self.tr("Favorite is not in the latest list"))
        prompt.setText(
            self.tr("{server} is not listed in the latest VPN Gate catalog.").format(
                server=server.hostname
            )
        )
        prompt.setInformativeText(self.tr("Refresh the list before trying this server."))
        refresh = prompt.addButton(self.tr("Refresh list"), QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton(self.tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        return prompt.clickedButton() is refresh

    def show_missing_address(self) -> None:
        QMessageBox.warning(
            self._parent,
            self.tr("Server address unavailable"),
            self.tr("This catalog entry has no IP address."),
        )

    def confirm_stop_service(self) -> bool:
        answer = QMessageBox.warning(
            self._parent,
            self.tr("Stop SoftEther VPN Client?"),
            self.tr("Stopping the client service will disconnect any active VPN connection."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_enable_firewall(self) -> bool:
        answer = QMessageBox.warning(
            self._parent,
            self.tr("Enable connected-state firewall?"),
            self.tr(
                "Sentry adds its own firewall table and leaves other firewall tables and rules "
                "unchanged. Existing rules can still block traffic. Sentry blocks forwarded "
                "traffic for the whole computer, including virtual machines and containers. "
                "It is enabled only for the current connected state. Boot-time behavior is not managed."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_release_firewall(self) -> bool:
        answer = QMessageBox.warning(
            self._parent,
            self.tr("Release Sentry firewall?"),
            self.tr(
                "This removes only the Sentry-owned firewall table. Traffic may then use the "
                "system's existing routes and firewall rules."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_repair_firewall(self) -> bool:
        answer = QMessageBox.warning(
            self._parent,
            self.tr("Repair Sentry firewall?"),
            self.tr(
                "Sentry will check for tables carrying its exact SoftEtherVPN-GUI owner label. "
                "It can remove all orphaned tables with that label, leave unrelated rules untouched, "
                "and apply a fresh policy after verifying the VPN path. Forwarded traffic can be "
                "blocked for virtual machines and containers."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_managed_shutdown(self) -> bool:
        """Confirm cleanup and shutdown of the managed VPN and Sentry service."""
        answer = QMessageBox.warning(
            self._parent,
            self.tr("Shut down VPN and Sentry?"),
            self.tr(
                "This disconnects the VPN, restores network settings recorded by Sentry, removes firewall tables labeled as owned by this app, stops the SoftEther VPN Client and Sentry services, then closes the GUI. It can interrupt network access. Other firewall tables and services are left untouched."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def choose_after_vpn_loss_with_firewall(self) -> str:
        """Offer recovery or release while defaulting dismissal to protection."""
        prompt = QMessageBox(self._parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setWindowTitle(self.tr("VPN connection lost"))
        prompt.setText(
            self.tr(
                "The VPN disconnected while the Sentry firewall is active. Direct traffic remains blocked, which may explain the loss of network access."
            )
        )
        prompt.setInformativeText(
            self.tr("Reconnect the VPN, release the Sentry firewall, or keep the firewall active.")
        )
        reconnect = prompt.addButton(self.tr("Reconnect VPN"), QMessageBox.ButtonRole.AcceptRole)
        release = prompt.addButton(self.tr("Release firewall"), QMessageBox.ButtonRole.DestructiveRole)
        keep = prompt.addButton(self.tr("Keep firewall active"), QMessageBox.ButtonRole.RejectRole)
        prompt.setDefaultButton(keep)
        prompt.exec()
        clicked = prompt.clickedButton()
        if clicked is reconnect:
            return "reconnect"
        if clicked is release:
            return "release"
        return "keep"

    def review_certificate(
        self, server: Server, result: dict[str, object]
    ) -> tuple[bool, str, int]:
        code = str(result.get("code", ""))
        fingerprint = str(result.get("certificate_sha256", ""))
        port = int(result.get("port", 0))
        pretty_fingerprint = self._format_fingerprint(fingerprint)
        prompt = QMessageBox(self._parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        if code == "server_certificate_changed":
            prompt.setWindowTitle(self.tr("VPN Gate certificate changed"))
            prompt.setText(
                self.tr(
                    "{server} is presenting a different certificate than the one you previously trusted."
                ).format(server=server.hostname)
            )
            old_fingerprint = str(result.get("previous_certificate_sha256", ""))
            old_pretty = self._format_fingerprint(old_fingerprint)
            prompt.setInformativeText(
                self.tr("A change may be legitimate after a server update, or may indicate impersonation. ")
                + self.tr("Previously pinned: {old}\nNew SHA-256: {new}\n\n").format(
                    old=old_pretty or self.tr("unknown"), new=pretty_fingerprint
                )
                + self.tr(
                    "Assume this relay can observe or log your destinations and traffic that is "
                    "not protected end-to-end (such as by HTTPS). Trusting this certificate does "
                    "not change that."
                )
            )
        else:
            prompt.setWindowTitle(self.tr("Trust this VPN Gate server certificate?"))
            prompt.setText(
                self.tr(
                    "This is the first connection to {server}. VPN Gate did not publish a "
                    "certificate fingerprint to verify against."
                ).format(server=server.hostname)
            )
            prompt.setInformativeText(
                self.tr("Server: {ip}:{port}\nSHA-256: {fingerprint}\n\n").format(
                    ip=server.ip, port=port, fingerprint=pretty_fingerprint
                )
                + self.tr(
                    "This first-use check cannot independently prove the server's identity. "
                    "Treat this free relay as untrusted: assume its operator can observe or log "
                    "your destinations and traffic that is not protected end-to-end (such as by "
                    "HTTPS). The certificate will be pinned for later connections."
                )
            )
        trust = prompt.addButton(self.tr("Trust and connect"), QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton(self.tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        accepted = prompt.clickedButton() is trust and bool(fingerprint) and 1 <= port <= 65535
        return accepted, fingerprint, port

    def confirm_start_service_and_connect(self, server: Server) -> bool:
        prompt = QMessageBox(self._parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setWindowTitle(self.tr("SoftEther Client is stopped"))
        prompt.setText(self.tr("Start the SoftEther VPN Client service before connecting."))
        prompt.setInformativeText(
            self.tr("Start the service now and continue connecting to the selected server?")
        )
        start = prompt.addButton(
            self.tr("Start service and connect"), QMessageBox.ButtonRole.AcceptRole
        )
        prompt.addButton(self.tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        return prompt.clickedButton() is start

    def offer_refresh(self, message: str) -> bool:
        prompt = QMessageBox(self._parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setWindowTitle(self.tr("VPN Gate connection did not start"))
        prompt.setText(message)
        prompt.setInformativeText(
            self.tr(
                "Refreshing may update the server's address or SoftEther port. If it still fails, "
                "choose another listed server; the VPN connection was not established."
            )
        )
        refresh = prompt.addButton(self.tr("Refresh list"), QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton(self.tr("Close"), QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        return prompt.clickedButton() is refresh

    def show_untrusted_certificate(self) -> None:
        QMessageBox.warning(
            self._parent,
            self.tr("Could not verify VPN Gate server"),
            self.tr(
                "SoftEther rejected the server certificate, so no VPN connection was established. "
                "This app does not bypass certificate verification."
            ),
        )

    def show_connection_failed(self, message: str, details: str) -> None:
        QMessageBox.warning(
            self._parent,
            self.tr("VPN connection failed"),
            f"{message}\n\n{details}".strip(),
        )

    def confirm_restart_after_permission_error(self) -> bool:
        prompt = QMessageBox(self._parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setWindowTitle(self.tr("Sentry permission denied"))
        prompt.setText(
            self.tr(
                "The GUI process cannot access Sentry's local control socket. A clean GUI restart can clear a stale GUI instance."
            )
        )
        prompt.setInformativeText(
            self.tr(
                "If access is still denied after restarting, sign out of Linux and sign back in so the desktop session reloads the softether-sentry group membership."
            )
        )
        restart = prompt.addButton(self.tr("Restart GUI"), QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton(self.tr("Keep open"), QMessageBox.ButtonRole.RejectRole)
        prompt.setDefaultButton(restart)
        prompt.exec()
        return prompt.clickedButton() is restart

    def show_sentry_unavailable(self, message: str) -> None:
        QMessageBox.warning(self._parent, self.tr("Could not contact Sentry"), message)

    def show_action_in_progress(self, message: str) -> None:
        QMessageBox.information(
            self._parent, self.tr("SoftEther action already running"), message
        )

    @staticmethod
    def _format_fingerprint(fingerprint: str) -> str:
        return ":".join(
            fingerprint[index:index + 2].upper()
            for index in range(0, len(fingerprint), 2)
        )


__all__ = ["ConnectionPrompts"]

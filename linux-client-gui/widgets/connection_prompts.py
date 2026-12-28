"""User-facing confirmation and error dialogs for VPN connection actions."""

from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget

from catalog import Server


class ConnectionPrompts:
    def __init__(self, parent: QWidget) -> None:
        self.parent = parent

    def confirm_refresh_unlisted(self, server: Server) -> bool:
        prompt = QMessageBox(self.parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setWindowTitle("Favorite is not in the latest list")
        prompt.setText(f"{server.hostname} is not listed in the latest VPN Gate catalog.")
        prompt.setInformativeText("Refresh the list before trying this server.")
        refresh = prompt.addButton("Refresh list", QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        return prompt.clickedButton() is refresh

    def show_missing_address(self) -> None:
        QMessageBox.warning(
            self.parent,
            "Server address unavailable",
            "This catalog entry has no IP address.",
        )

    def confirm_stop_service(self) -> bool:
        answer = QMessageBox.warning(
            self.parent,
            "Stop SoftEther VPN Client?",
            "Stopping the client service will disconnect any active VPN connection.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_enable_firewall(self) -> bool:
        answer = QMessageBox.warning(
            self.parent,
            "Enable connected-state firewall?",
            "This changes firewall rules for the whole computer and can block traffic for every user and service. It is enabled only for the current connected state. Boot-time behavior is not managed or verified.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_release_firewall(self) -> bool:
        answer = QMessageBox.warning(
            self.parent,
            "Release Sentry firewall?",
            "This removes only the Sentry-owned firewall table. Traffic may then use the system's existing routes and firewall rules.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def confirm_repair_firewall(self) -> bool:
        answer = QMessageBox.warning(
            self.parent,
            "Repair Sentry firewall?",
            "Sentry will reapply its saved connected-state policy only if the active VPN path still matches. Other firewall tables are not changed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def review_certificate(
        self, server: Server, result: dict[str, object]
    ) -> tuple[bool, str, int]:
        code = str(result.get("code", ""))
        fingerprint = str(result.get("certificate_sha256", ""))
        port = int(result.get("port", 0))
        pretty_fingerprint = self._format_fingerprint(fingerprint)
        prompt = QMessageBox(self.parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        if code == "server_certificate_changed":
            prompt.setWindowTitle("VPN Gate certificate changed")
            prompt.setText(
                f"{server.hostname} is presenting a different certificate than the one you previously trusted."
            )
            old_fingerprint = str(result.get("previous_certificate_sha256", ""))
            old_pretty = self._format_fingerprint(old_fingerprint)
            prompt.setInformativeText(
                "A change may be legitimate after a server update, or may indicate impersonation. "
                f"Previously pinned: {old_pretty or 'unknown'}\nNew SHA-256: {pretty_fingerprint}\n\n"
                "Assume this relay can observe or log your destinations and traffic that is not "
                "protected end-to-end (such as by HTTPS). Trusting this certificate does not change that."
            )
        else:
            prompt.setWindowTitle("Trust this VPN Gate server certificate?")
            prompt.setText(
                f"This is the first connection to {server.hostname}. VPN Gate did not publish a certificate fingerprint to verify against."
            )
            prompt.setInformativeText(
                f"Server: {server.ip}:{port}\nSHA-256: {pretty_fingerprint}\n\n"
                "This first-use check cannot independently prove the server's identity. "
                "Treat this free relay as untrusted: assume its operator can observe or log your destinations "
                "and traffic that is not protected end-to-end (such as by HTTPS). The certificate will be "
                "pinned for later connections."
            )
        trust = prompt.addButton("Trust and connect", QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        accepted = prompt.clickedButton() is trust and bool(fingerprint) and 1 <= port <= 65535
        return accepted, fingerprint, port

    def confirm_start_service_and_connect(self, server: Server) -> bool:
        prompt = QMessageBox(self.parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setWindowTitle("SoftEther Client is stopped")
        prompt.setText("Start the SoftEther VPN Client service before connecting.")
        prompt.setInformativeText(
            "Start the service now and continue connecting to the selected server?"
        )
        start = prompt.addButton("Start service and connect", QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        return prompt.clickedButton() is start

    def offer_refresh(self, message: str) -> bool:
        prompt = QMessageBox(self.parent)
        prompt.setIcon(QMessageBox.Icon.Warning)
        prompt.setWindowTitle("VPN Gate connection did not start")
        prompt.setText(message)
        prompt.setInformativeText(
            "Refreshing may update the server's address or SoftEther port. If it still fails, "
            "choose another listed server; the VPN connection was not established."
        )
        refresh = prompt.addButton("Refresh list", QMessageBox.ButtonRole.AcceptRole)
        prompt.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        prompt.exec()
        return prompt.clickedButton() is refresh

    def show_untrusted_certificate(self) -> None:
        QMessageBox.warning(
            self.parent,
            "Could not verify VPN Gate server",
            "SoftEther rejected the server certificate, so no VPN connection was established. "
            "This app does not bypass certificate verification.",
        )

    def show_connection_failed(self, message: str, details: str) -> None:
        QMessageBox.warning(
            self.parent,
            "VPN connection failed",
            f"{message}\n\n{details}".strip(),
        )

    def show_sentry_unavailable(self, message: str) -> None:
        QMessageBox.warning(self.parent, "Could not contact Sentry", message)

    def show_action_in_progress(self, message: str) -> None:
        QMessageBox.information(self.parent, "SoftEther action already running", message)

    @staticmethod
    def _format_fingerprint(fingerprint: str) -> str:
        return ":".join(
            fingerprint[index:index + 2].upper()
            for index in range(0, len(fingerprint), 2)
        )


__all__ = ["ConnectionPrompts"]

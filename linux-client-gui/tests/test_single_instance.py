from __future__ import annotations

import pytest
from PySide6.QtCore import QCoreApplication

from single_instance import SingleInstanceGuard


def test_second_instance_requests_activation_from_primary(tmp_path):
    app = QCoreApplication.instance() or QCoreApplication([])
    application_name = "SoftEtherGuiTest"
    primary = SingleInstanceGuard(application_name, tmp_path)
    secondary = SingleInstanceGuard(application_name, tmp_path)
    activations = []
    primary.activate_requested.connect(lambda: activations.append(True))

    try:
        try:
            assert primary.start() is True
        except RuntimeError as error:
            if "Unknown error 1" in str(error):
                pytest.skip("This sandbox does not permit local GUI activation sockets.")
            raise
        assert secondary.start() is False
        app.processEvents()
        assert activations == [True]
    finally:
        secondary.close()
        primary.close()


def test_primary_guard_can_restart_after_close(tmp_path):
    application_name = "SoftEtherGuiRestartTest"
    first = SingleInstanceGuard(application_name, tmp_path)
    second = SingleInstanceGuard(application_name, tmp_path)
    try:
        try:
            assert first.start() is True
        except RuntimeError as error:
            if "Unknown error 1" in str(error):
                pytest.skip("This sandbox does not permit local GUI activation sockets.")
            raise
    finally:
        first.close()
    try:
        assert second.start() is True
    finally:
        second.close()

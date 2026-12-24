import ipaddress
import threading

import pytest

from sentry.dhcp_address import AddressManagerError
from sentry.dhcp_client import DhcpLeaseGrant
from sentry.dhcp_lifecycle import LeaseLifecycleError, LeaseLifecycleResult, LifecycleEvent
from sentry.lease import IPv4Lease
from sentry.network_session import DhcpNetworkSession

RELAY = "115.179.206.241"
GRANT = DhcpLeaseGrant(
    IPv4Lease(ipaddress.IPv4Interface("10.211.2.4/16"), 3600),
    ipaddress.IPv4Address("10.211.254.254"),
)


class FakeAddressManager:
    def __init__(self):
        self.recoveries = 0
        self.recovery_error = None

    def recover(self):
        self.recoveries += 1
        if self.recovery_error:
            raise self.recovery_error
        return self.recoveries == 1


class FakeLifecycle:
    def __init__(self, *, start_error=None, stop_error=None):
        self.start_error = start_error
        self.stop_error = stop_error
        self.active_grant = None
        self.next_result = None
        self.started = 0
        self.stopped = 0

    def start(self):
        self.started += 1
        if self.start_error:
            raise self.start_error
        self.active_grant = GRANT
        return LeaseLifecycleResult(
            LifecycleEvent.ACQUIRED, str(GRANT.lease.address), detail="lease acquired"
        )

    def poll(self):
        result = self.next_result
        if result and result.event in {LifecycleEvent.EXPIRED, LifecycleEvent.REJECTED}:
            self.active_grant = None
        return result

    def stop(self):
        self.stopped += 1
        if self.stop_error:
            raise self.stop_error
        self.active_grant = None
        return True


def make_session(lifecycle=None, manager=None):
    lifecycle = lifecycle or FakeLifecycle()
    manager = manager or FakeAddressManager()
    created = []

    def factory(interface, relay):
        created.append((interface, relay))
        return lifecycle

    session = DhcpNetworkSession(manager, factory)
    session.recover()
    return session, lifecycle, manager, created


def test_start_owns_one_validated_lease_and_reports_status():
    session, lifecycle, _manager, created = make_session()

    status = session.start("vpn_vpngate", RELAY)

    assert lifecycle.started == 1
    assert created == [("vpn_vpngate", RELAY)]
    assert status.phase == "active"
    assert status.address == "10.211.2.4/16"
    assert status.lifetime_seconds == 3600


@pytest.mark.parametrize("interface,relay", [("bad/name", RELAY), ("vpn0", "not-ip")])
def test_start_rejects_invalid_adapter_or_relay(interface, relay):
    session, _lifecycle, _manager, created = make_session()

    status = session.start(interface, relay)

    assert status.phase == "failed"
    assert created == []


def test_start_refuses_a_second_lease_while_one_is_active():
    session, lifecycle, _manager, created = make_session()
    session.start("vpn_vpngate", RELAY)

    status = session.start("vpn_other", "115.179.206.242")

    assert status.phase == "busy"
    assert lifecycle.started == 1
    assert created == [("vpn_vpngate", RELAY)]


def test_start_failure_leaves_session_idle_and_reports_reason():
    lifecycle = FakeLifecycle(start_error=LeaseLifecycleError("dhcp_timeout", "timed out"))
    session, _lifecycle, _manager, _created = make_session(lifecycle)

    status = session.start("vpn_vpngate", RELAY)

    assert status.phase == "failed"
    assert "timed out" in status.detail
    assert session.lifecycle is None


def test_pre_start_adapter_correlation_failure_is_visible_in_session_status():
    session, lifecycle, _manager, _created = make_session()

    status = session.report_start_failure("could not match the SoftEther adapter")

    assert status.phase == "failed"
    assert "could not match" in status.detail
    assert lifecycle.started == 0


def test_poll_keeps_active_status_when_no_lifecycle_event_is_due():
    session, lifecycle, _manager, _created = make_session()
    session.start("vpn_vpngate", RELAY)
    lifecycle.next_result = None

    status = session.poll()

    assert status.phase == "active"
    assert status.address == "10.211.2.4/16"


@pytest.mark.parametrize("event", [LifecycleEvent.EXPIRED, LifecycleEvent.REJECTED])
def test_poll_clears_session_when_lease_expires_or_is_rejected(event):
    session, lifecycle, _manager, _created = make_session()
    session.start("vpn_vpngate", RELAY)
    lifecycle.next_result = LeaseLifecycleResult(event, "10.211.2.4/16", detail=event.value)

    status = session.poll()

    assert status.phase == "idle"
    assert status.address == "10.211.2.4/16"
    assert session.lifecycle is None


def test_stop_releases_managed_lease_and_clears_session():
    session, lifecycle, _manager, _created = make_session()
    session.start("vpn_vpngate", RELAY)

    status = session.stop()

    assert lifecycle.stopped == 1
    assert status.phase == "idle"
    assert session.lifecycle is None


def test_stop_waits_for_in_progress_lease_poll():
    session, lifecycle, _manager, _created = make_session()
    session.start("vpn_vpngate", RELAY)
    poll_entered = threading.Event()
    finish_poll = threading.Event()
    stop_called = threading.Event()

    def blocking_poll():
        poll_entered.set()
        finish_poll.wait(timeout=1)
        return None

    def tracked_stop():
        stop_called.set()
        lifecycle.active_grant = None
        return True

    lifecycle.poll = blocking_poll
    lifecycle.stop = tracked_stop
    poll_thread = threading.Thread(target=session.poll)
    stop_thread = threading.Thread(target=session.stop)

    poll_thread.start()
    assert poll_entered.wait(timeout=1)
    stop_thread.start()
    assert not stop_called.wait(timeout=0.05)

    finish_poll.set()
    poll_thread.join(timeout=1)
    stop_thread.join(timeout=1)

    assert not poll_thread.is_alive()
    assert not stop_thread.is_alive()
    assert stop_called.is_set()


def test_recover_removes_previous_journaled_address_on_service_start():
    manager = FakeAddressManager()
    lifecycle = FakeLifecycle()
    session = DhcpNetworkSession(manager, lambda _interface, _relay: lifecycle)

    status = session.recover()

    assert manager.recoveries == 1
    assert status.phase == "idle"
    assert "previous journaled" in status.detail


def test_recovery_failure_blocks_startup_from_claiming_idle():
    manager = FakeAddressManager()
    manager.recovery_error = AddressManagerError("address_remove_failed", "ip failed")
    lifecycle = FakeLifecycle()
    session = DhcpNetworkSession(manager, lambda _interface, _relay: lifecycle)

    status = session.recover()
    connect_status = session.start("vpn_vpngate", RELAY)

    assert status.phase == "recovery_failed"
    assert "ip failed" in status.detail
    assert connect_status.phase == "recovery_failed"
    assert lifecycle.started == 0

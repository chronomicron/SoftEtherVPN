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
    ipaddress.IPv4Address("10.211.254.254"),
    (ipaddress.IPv4Address("10.211.254.254"), ipaddress.IPv4Address("8.8.8.8")),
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
        self.poll_error = None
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
        if self.poll_error:
            raise self.poll_error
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


class FakeNetworkConfigurator:
    def __init__(self, *, guarded=False, routes_present=True):
        self._guarded = guarded
        self._routes_present = routes_present
        self.applied = []
        self.releases = 0
        self.apply_error = None

    @property
    def guarded(self):
        return self._guarded

    def routes_present(self):
        return self._routes_present

    def apply(self, **kwargs):
        self.applied.append(kwargs)
        if self.apply_error:
            raise self.apply_error
        self._guarded = True

    def release(self):
        self.releases += 1
        self._guarded = False


def test_start_owns_one_validated_lease_and_reports_status():
    session, lifecycle, _manager, created = make_session()

    status = session.start("vpn_vpngate", RELAY)

    assert lifecycle.started == 1
    assert created == [("vpn_vpngate", RELAY)]
    assert status.phase == "active"
    assert status.address == "10.211.2.4/16"
    assert status.lifetime_seconds == 3600


def test_managed_start_applies_routes_and_dns_from_the_validated_lease():
    lifecycle = FakeLifecycle()
    configurator = FakeNetworkConfigurator()
    session = DhcpNetworkSession(
        FakeAddressManager(),
        lambda _interface, _relay: lifecycle,
        network_configurator=configurator,
    )
    session.recover()

    status = session.start("vpn_vpngate", RELAY)

    assert status.phase == "active"
    assert status.route_status == status.dns_status == "active"
    assert configurator.applied == [{
        "relay_ip": RELAY,
        "interface": "vpn_vpngate",
        "subnet": "10.211.0.0/16",
        "gateway": "10.211.254.254",
        "dns_servers": ("10.211.254.254", "8.8.8.8"),
    }]


def test_explicit_stop_restores_network_settings_after_lease_release():
    lifecycle = FakeLifecycle()
    configurator = FakeNetworkConfigurator()
    session = DhcpNetworkSession(
        FakeAddressManager(), lambda _interface, _relay: lifecycle,
        network_configurator=configurator,
    )
    session.recover()
    session.start("vpn_vpngate", RELAY)

    status = session.stop()

    assert lifecycle.stopped == 1
    assert configurator.releases == 1
    assert status.phase == "idle"
    assert status.route_status == status.dns_status == "restored"
    assert "journaled adapter address was removed" in status.detail
    assert "VPN DNS and Sentry-owned routes were restored" in status.detail

    repeated = session.stop()

    assert repeated == status
    assert lifecycle.stopped == 1
    assert configurator.releases == 1
    assert repeated.detail.count("VPN DNS and Sentry-owned routes were restored") == 1


def test_startup_retains_a_durable_route_dns_guard_until_explicit_stop():
    configurator = FakeNetworkConfigurator(guarded=True)
    session = DhcpNetworkSession(
        FakeAddressManager(), network_configurator=configurator
    )

    startup = session.recover()
    connect = session.start("vpn_vpngate", RELAY)
    release = session.stop()

    assert startup.phase == "guarded"
    assert connect.phase == "guarded"
    assert release.phase == "idle"
    assert release.route_status == release.dns_status == "restored"
    assert "Previous VPN route or DNS settings remain installed" not in release.detail
    assert configurator.releases == 1


def test_tunnel_loss_reports_missing_live_routes_despite_durable_journal():
    configurator = FakeNetworkConfigurator(routes_present=False)
    lifecycle = FakeLifecycle()
    session = DhcpNetworkSession(
        FakeAddressManager(), lambda _interface, _relay: lifecycle,
        network_configurator=configurator,
    )
    session.recover()
    session.start("vpn_vpngate", RELAY)

    status = session.vpn_lost()

    assert status.phase == "guarded"
    assert status.route_status == "unknown"
    assert status.dns_status == "guarded"
    assert "VPN routes are not all present" in status.detail
    assert "unless the Sentry firewall is active" in status.detail


def test_service_shutdown_removes_address_but_retains_route_dns_guard():
    lifecycle = FakeLifecycle()
    configurator = FakeNetworkConfigurator()
    manager = FakeAddressManager()
    session = DhcpNetworkSession(
        manager, lambda _interface, _relay: lifecycle,
        network_configurator=configurator,
    )
    session.recover()
    session.start("vpn_vpngate", RELAY)

    status = session.shutdown_preserving_guard()

    assert lifecycle.stopped == 1
    assert manager.recoveries == 2
    assert configurator.releases == 0
    assert status.phase == "guarded"


def test_changed_dhcp_route_or_dns_options_on_renewal_retain_guard_for_disconnect():
    lifecycle = FakeLifecycle()
    configurator = FakeNetworkConfigurator()
    manager = FakeAddressManager()
    session = DhcpNetworkSession(
        manager, lambda _interface, _relay: lifecycle,
        network_configurator=configurator,
    )
    session.recover()
    session.start("vpn_vpngate", RELAY)
    lifecycle.active_grant = DhcpLeaseGrant(
        GRANT.lease,
        GRANT.server_identifier,
        GRANT.default_gateway,
        (ipaddress.IPv4Address("1.1.1.1"),),
    )
    lifecycle.next_result = LeaseLifecycleResult(
        LifecycleEvent.RENEWED, "10.211.2.4/16", detail="renewed"
    )

    status = session.poll()

    assert status.phase == "guarded"
    assert "changed the VPN address, gateway, or DNS" in status.detail
    assert configurator.guarded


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


def test_poll_error_retries_local_address_cleanup_until_it_succeeds():
    manager = FakeAddressManager()
    lifecycle = FakeLifecycle()
    session, lifecycle, manager, _created = make_session(lifecycle, manager)
    session.start("vpn_vpngate", RELAY)
    lifecycle.poll_error = LeaseLifecycleError("renew_failed", "renewal failed")
    manager.recovery_error = AddressManagerError("address_remove_failed", "ip unavailable")

    first = session.poll()

    assert first.phase == "cleanup_pending"
    assert "ip unavailable" in first.detail
    assert session.lifecycle is None

    manager.recovery_error = None
    second = session.poll()

    assert second.phase == "failed"
    assert "renewal failed" in second.detail
    assert manager.recoveries == 3  # startup recovery, first failure, retry


def test_stop_error_retries_local_address_cleanup_until_it_succeeds():
    manager = FakeAddressManager()
    lifecycle = FakeLifecycle(stop_error=LeaseLifecycleError("release_failed", "release failed"))
    session, _lifecycle, manager, _created = make_session(lifecycle, manager)
    session.start("vpn_vpngate", RELAY)
    manager.recovery_error = AddressManagerError("address_remove_failed", "ip unavailable")

    first = session.stop()

    assert first.phase == "cleanup_pending"
    assert session.lifecycle is None
    manager.recovery_error = None
    second = session.stop()

    assert second.phase == "idle"
    assert manager.recoveries == 3  # startup recovery, failed stop, retry


def test_start_error_keeps_interface_for_failed_address_cleanup_retry():
    manager = FakeAddressManager()
    lifecycle = FakeLifecycle(start_error=LeaseLifecycleError("apply_failed", "apply failed"))
    session, _lifecycle, _manager, _created = make_session(lifecycle, manager)
    manager.recovery_error = AddressManagerError("address_remove_failed", "ip unavailable")

    first = session.start("vpn_vpngate", RELAY)

    assert first.phase == "cleanup_pending"
    assert first.interface == "vpn_vpngate"
    manager.recovery_error = None
    second = session.poll()

    assert second.phase == "failed"
    assert second.interface is None


def test_vpn_lost_removes_address_without_remote_dhcp_release():
    session, lifecycle, manager, _created = make_session()
    session.start("vpn_vpngate", RELAY)

    status = session.vpn_lost()

    assert status.phase == "vpn_lost"
    assert "address was removed" in status.detail
    assert lifecycle.stopped == 0
    assert manager.recoveries == 2
    assert session.lifecycle is None


def test_vpn_lost_cleanup_remains_pending_and_is_retried():
    session, _lifecycle, manager, _created = make_session()
    session.start("vpn_vpngate", RELAY)
    manager.recovery_error = AddressManagerError("address_remove_failed", "ip unavailable")

    first = session.vpn_lost()

    assert first.phase == "cleanup_pending"
    manager.recovery_error = None
    second = session.poll()

    assert second.phase == "vpn_lost"
    assert "address was removed" in second.detail

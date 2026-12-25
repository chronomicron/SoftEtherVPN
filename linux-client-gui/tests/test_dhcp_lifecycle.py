import ipaddress

import pytest

from sentry.dhcp_address import AddressManagerError
from sentry.dhcp_client import DhcpClientError, DhcpLeaseGrant
from sentry.dhcp_lifecycle import DhcpLeaseLifecycle, LeaseLifecycleError, LifecycleEvent
from sentry.lease import IPv4Lease

RELAY = "115.179.206.241"
SERVER = ipaddress.IPv4Address("10.211.254.254")
ADDRESS = ipaddress.IPv4Interface("10.211.2.4/16")


def make_grant(lifetime=3600):
    return DhcpLeaseGrant(IPv4Lease(ADDRESS, lifetime), SERVER)


class FakeClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeClient:
    def __init__(self, grant=None):
        self.grant = grant or make_grant()
        self.calls = []
        self.renew_error = None
        self.rebind_error = None
        self.release_error = None

    def acquire(self, relay_ip):
        self.calls.append(("acquire", relay_ip))
        return self.grant

    def renew(self, grant, relay_ip):
        self.calls.append(("renew", grant, relay_ip))
        if self.renew_error:
            raise self.renew_error
        return self.grant

    def rebind(self, grant, relay_ip):
        self.calls.append(("rebind", grant, relay_ip))
        if self.rebind_error:
            raise self.rebind_error
        return self.grant

    def release(self, grant):
        self.calls.append(("release", grant))
        if self.release_error:
            raise self.release_error


class FakeAddressManager:
    def __init__(self):
        self.applied = []
        self.releases = 0
        self.recoveries = 0
        self.apply_error = None

    def apply(self, interface, grant):
        self.applied.append((interface, grant))
        if self.apply_error:
            raise self.apply_error

    def release(self):
        self.releases += 1
        return True

    def recover(self):
        self.recoveries += 1
        return True


def make_lifecycle(client=None, address_manager=None, clock=None, retry_seconds=60):
    client = client or FakeClient()
    address_manager = address_manager or FakeAddressManager()
    clock = clock or FakeClock()
    lifecycle = DhcpLeaseLifecycle(
        client,
        address_manager,
        "vpn_vpngate",
        RELAY,
        monotonic=clock,
        retry_seconds=retry_seconds,
    )
    return lifecycle, client, address_manager, clock


def test_start_applies_lease_and_sets_t1_t2_and_expiry_deadlines():
    lifecycle, client, manager, clock = make_lifecycle()

    result = lifecycle.start()

    assert result.event is LifecycleEvent.ACQUIRED
    assert lifecycle.renew_at == clock.now + 1800
    assert lifecycle.rebind_at == clock.now + 3150
    assert lifecycle.expires_at == clock.now + 3600
    assert lifecycle.seconds_until_action() == 1800
    assert client.calls == [("acquire", RELAY)]
    assert manager.applied == [("vpn_vpngate", client.grant)]


def test_lease_clock_starts_when_ack_is_received_before_address_application():
    clock = FakeClock()

    class SlowAddressManager(FakeAddressManager):
        def apply(self, interface, grant):
            super().apply(interface, grant)
            clock.advance(10)

    lifecycle, _client, _manager, _clock = make_lifecycle(
        address_manager=SlowAddressManager(), clock=clock
    )

    lifecycle.start()

    assert lifecycle.expires_at == 100 + 3600
    assert lifecycle.renew_at == 100 + 1800
    assert lifecycle.seconds_until_action() == 1790


def test_renewal_ack_reapplies_address_lifetime_and_resets_schedule():
    lifecycle, client, manager, clock = make_lifecycle()
    lifecycle.start()
    clock.advance(1800)

    result = lifecycle.poll()

    assert result.event is LifecycleEvent.RENEWED
    assert [call[0] for call in client.calls] == ["acquire", "renew"]
    assert len(manager.applied) == 2
    assert lifecycle.renew_at == clock.now + 1800
    assert lifecycle.rebind_at == clock.now + 3150
    assert lifecycle.expires_at == clock.now + 3600


def test_failed_renewal_retries_before_t2_then_rebinds():
    client = FakeClient()
    client.renew_error = DhcpClientError("dhcp_timeout", "no ACK")
    lifecycle, client, _, clock = make_lifecycle(client)
    lifecycle.start()
    clock.advance(1800)

    first = lifecycle.poll()
    assert first.event is LifecycleEvent.RETRY_SCHEDULED
    assert first.retry_in_seconds == 60
    assert lifecycle.seconds_until_action() == 60

    clock.advance(60)
    second = lifecycle.poll()
    assert second.event is LifecycleEvent.RETRY_SCHEDULED
    assert [call[0] for call in client.calls] == ["acquire", "renew", "renew"]

    clock.now = lifecycle.rebind_at
    client.rebind_error = DhcpClientError("dhcp_timeout", "no ACK")
    rebound = lifecycle.poll()
    assert rebound.event is LifecycleEvent.RETRY_SCHEDULED
    assert client.calls[-1][0] == "rebind"


def test_retry_never_runs_past_expiry_and_expiry_removes_address():
    client = FakeClient(make_grant(lifetime=300))
    client.renew_error = DhcpClientError("dhcp_timeout", "no ACK")
    lifecycle, client, manager, clock = make_lifecycle(client, retry_seconds=300)
    lifecycle.start()
    clock.advance(150)

    failed = lifecycle.poll()

    assert failed.event is LifecycleEvent.RETRY_SCHEDULED
    assert failed.retry_in_seconds == 150
    assert lifecycle.seconds_until_action() == 150
    clock.advance(150)

    expired = lifecycle.poll()

    assert expired.event is LifecycleEvent.EXPIRED
    assert lifecycle.active_grant is None
    assert lifecycle.seconds_until_action() is None
    assert manager.releases == 1


def test_rebind_ack_reapplies_address_and_starts_a_new_lease_window():
    client = FakeClient()
    client.renew_error = DhcpClientError("dhcp_timeout", "renew timed out")
    lifecycle, client, manager, clock = make_lifecycle(client)
    lifecycle.start()
    clock.now = lifecycle.rebind_at

    result = lifecycle.poll()

    assert result.event is LifecycleEvent.REBOUND
    assert client.calls[-1][0] == "rebind"
    assert len(manager.applied) == 2
    assert lifecycle.renew_at == clock.now + 1800


@pytest.mark.parametrize("error_code", ["dhcp_nak", "lease_rejected", "server_changed"])
def test_terminal_renewal_response_removes_address_and_clears_state(error_code):
    client = FakeClient()
    client.renew_error = DhcpClientError(error_code, "lease refused")
    lifecycle, _, manager, clock = make_lifecycle(client)
    lifecycle.start()
    clock.advance(1800)

    result = lifecycle.poll()

    assert result.event is LifecycleEvent.REJECTED
    assert lifecycle.active_grant is None
    assert manager.releases == 1


def test_failed_initial_address_application_recovers_and_releases_dhcp_lease():
    client = FakeClient()
    manager = FakeAddressManager()
    manager.apply_error = AddressManagerError("address_apply_failed", "ip error")
    lifecycle, client, manager, _ = make_lifecycle(client, manager)

    with pytest.raises(LeaseLifecycleError) as error:
        lifecycle.start()

    assert error.value.code == "address_apply_failed"
    assert [call[0] for call in client.calls] == ["acquire", "release"]
    assert manager.recoveries == 1
    assert lifecycle.active_grant is None


def test_stop_removes_local_address_even_when_remote_release_fails():
    client = FakeClient()
    client.release_error = DhcpClientError("transport_failed", "socket error")
    lifecycle, client, manager, _ = make_lifecycle(client)
    lifecycle.start()

    with pytest.raises(LeaseLifecycleError) as error:
        lifecycle.stop()

    assert error.value.code == "transport_failed"
    assert client.calls[-1][0] == "release"
    assert manager.releases == 1
    assert lifecycle.active_grant is None


def test_poll_before_deadline_is_noop_and_idle_poll_is_noop():
    lifecycle, _, _, clock = make_lifecycle()

    assert lifecycle.poll() is None
    lifecycle.start()

    assert lifecycle.poll() is None
    clock.advance(1800)
    assert lifecycle.poll().event is LifecycleEvent.RENEWED

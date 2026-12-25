import ipaddress

import pytest

from sentry.lease import (
    MAX_LEASE_SECONDS,
    MIN_LEASE_SECONDS,
    LeaseValidationError,
    parse_ipv4_lease,
    validate_default_gateway,
    validate_no_subnet_overlap,
)


def valid_lease(**overrides):
    values = {
        "address_text": "10.211.2.4",
        "subnet_mask_text": "255.255.0.0",
        "lifetime_text": "3600",
        "relay_ip_text": "115.179.206.241",
    }
    values.update(overrides)
    return parse_ipv4_lease(**values)


def test_parses_address_and_lifetime():
    lease = valid_lease()

    assert lease.address == ipaddress.IPv4Interface("10.211.2.4/16")
    assert lease.lifetime_seconds == 3600


def test_validates_default_gateway_inside_lease_subnet():
    lease = valid_lease()
    gateway = ipaddress.IPv4Address("10.211.254.254")

    assert validate_default_gateway(lease, gateway) == gateway


@pytest.mark.parametrize(
    "gateway",
    ["10.212.0.1", "10.211.2.4", "10.211.0.0", "10.211.255.255", "0.0.0.0"],
)
def test_rejects_default_gateway_outside_subnet_or_not_usable(gateway):
    lease = valid_lease()

    with pytest.raises(LeaseValidationError, match="not a usable address"):
        validate_default_gateway(lease, ipaddress.IPv4Address(gateway))


def test_requires_valid_relay_and_rejects_relay_in_lease_subnet():
    with pytest.raises(LeaseValidationError) as missing:
        valid_lease(relay_ip_text="")
    assert missing.value.code == "invalid_relay"

    with pytest.raises(LeaseValidationError) as overlap:
        valid_lease(relay_ip_text="10.211.254.254")
    assert overlap.value.code == "relay_subnet_overlap"


@pytest.mark.parametrize(
    "address,mask",
    [
        ("0.0.0.0", "255.255.0.0"),
        ("127.0.0.1", "255.0.0.0"),
        ("169.254.1.2", "255.255.0.0"),
        ("224.0.0.1", "255.255.0.0"),
        ("10.211.0.0", "255.255.0.0"),
        ("10.211.255.255", "255.255.0.0"),
    ],
)
def test_rejects_unusable_or_network_addresses(address, mask):
    with pytest.raises(LeaseValidationError) as error:
        valid_lease(address_text=address, subnet_mask_text=mask)
    assert error.value.code == "invalid_lease"


def test_rejects_noncontiguous_and_out_of_range_prefixes():
    for mask in ("255.0.255.0", "0.0.255.255", "255.255.255.252", "0.0.0.0"):
        with pytest.raises(LeaseValidationError) as error:
            valid_lease(subnet_mask_text=mask)
        assert error.value.code == "invalid_lease"


def test_rejects_missing_invalid_or_short_lifetime_and_caps_long_lifetime():
    for lifetime in ("", "abc", "299"):
        with pytest.raises(LeaseValidationError) as error:
            valid_lease(lifetime_text=lifetime)
        assert error.value.code == "invalid_lifetime"

    assert valid_lease(lifetime_text="172800").lifetime_seconds == MAX_LEASE_SECONDS
    assert MIN_LEASE_SECONDS == 300


def test_rejects_overlap_with_existing_network_or_route():
    lease = valid_lease()

    with pytest.raises(LeaseValidationError) as error:
        validate_no_subnet_overlap(
            lease,
            [ipaddress.IPv4Network("10.211.128.0/17")],
        )

    assert error.value.code == "subnet_overlap"


def test_allows_nonoverlapping_existing_networks():
    lease = valid_lease()

    validate_no_subnet_overlap(
        lease,
        [ipaddress.IPv4Network("192.168.1.0/24"), ipaddress.IPv4Network("172.17.0.0/16")],
    )

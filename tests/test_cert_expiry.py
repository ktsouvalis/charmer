"""cert_not_after_utc works with cryptography >= 42 and with 41 (Ubuntu 24.04)."""
import datetime as dt

from charmer.phases.pangolin_phase import cert_not_after_utc

WHEN = dt.datetime(2027, 2, 17, 9, 27, 35)


class Crypto42Cert:
    not_valid_after_utc = WHEN.replace(tzinfo=dt.timezone.utc)
    not_valid_after = WHEN


class Crypto41Cert:
    not_valid_after = WHEN  # naive, in UTC; no *_utc attribute


def test_uses_aware_attribute_when_present():
    assert cert_not_after_utc(Crypto42Cert()) == WHEN.replace(tzinfo=dt.timezone.utc)


def test_falls_back_to_naive_attribute_on_cryptography_41():
    got = cert_not_after_utc(Crypto41Cert())
    assert got.tzinfo is dt.timezone.utc
    assert got == WHEN.replace(tzinfo=dt.timezone.utc)
    assert (got - dt.datetime.now(dt.timezone.utc)).days != 0  # aware arithmetic works

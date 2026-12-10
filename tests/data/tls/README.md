# Test-only TLS files

A self-signed certificate for `127.0.0.1` and its key, valid 100 years.
`tests/test_recon_openshift.py` uses them for its fake API server behind TLS.
They protect nothing. Never use them outside the tests.

`test-only-other-*.pem` is a second one, for the host name `other.example`.
`tests/test_recon_ldap.py` uses both to check that a certificate for another host is refused.

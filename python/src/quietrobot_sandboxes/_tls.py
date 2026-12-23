"""The TLS settings every HTTPS call here uses.

Python's default context trusts whatever certificates its own OpenSSL was built
to find. That is often nothing: the python.org installer on macOS ships with an
empty store until "Install Certificates.command" is run, and the standalone
`qr` binaries carry an OpenSSL that looks in a folder of the machine that built
them. Either way every call fails with CERTIFICATE_VERIFY_FAILED.

So the context is chosen in this order:

1. $SSL_CERT_FILE or $SSL_CERT_DIR, when set: the default context, which reads
   them, so a proxy's or a company's own CA keeps working.
2. truststore, when installed (the `qr` binaries include it): the operating
   system's own trust store (Keychain on macOS, the Windows store, the system
   bundle on Linux), including any CA the user or their company added there.
3. The default context, topped up when it holds no CA certificates with
   certifi's bundle, when installed, else the first system bundle that exists.
"""

from __future__ import annotations

import os
import ssl
import threading
from typing import Optional

# Where operating systems keep a PEM bundle: macOS and the BSDs, Debian and
# Ubuntu, Fedora and RHEL, openSUSE, Alpine.
_SYSTEM_BUNDLES = (
    "/etc/ssl/cert.pem",
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
    "/etc/ssl/ca-bundle.pem",
    "/usr/local/etc/openssl/cert.pem",
)

_lock = threading.Lock()
_cached: Optional[ssl.SSLContext] = None


def _after_fork() -> None:
    """Another thread may have held the lock when the process was forked: the child has no such thread."""
    global _lock
    _lock = threading.Lock()


if hasattr(os, "register_at_fork"):  # not on Windows, which has no fork
    os.register_at_fork(after_in_child=_after_fork)


def context() -> ssl.SSLContext:
    """The SSL context for HTTPS calls, made once and shared (contexts are thread-safe)."""
    global _cached
    if _cached is None:
        with _lock:
            if _cached is None:
                _cached = _make()
    return _cached


def _make() -> ssl.SSLContext:
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return ssl.create_default_context()
    try:
        import truststore  # type: ignore[import-not-found]

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:  # not installed, or the platform's store can't be used
        pass
    ctx = ssl.create_default_context()
    if ctx.cert_store_stats().get("x509_ca", 0) == 0:
        bundle = _fallback_bundle()
        if bundle:
            try:
                ctx.load_verify_locations(cafile=bundle)
            except (OSError, ssl.SSLError):
                pass
    return ctx


def _fallback_bundle() -> Optional[str]:
    try:
        import certifi  # type: ignore[import-not-found]

        path = certifi.where()
        if os.path.isfile(path):
            return path
    except Exception:
        pass
    for path in _SYSTEM_BUNDLES:
        if os.path.isfile(path):
            return path
    return None

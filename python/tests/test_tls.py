import ssl
import sys
import types

from quietrobot_sandboxes import _tls


def _fresh(monkeypatch):
    monkeypatch.setattr(_tls, "_cached", None)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.delenv("SSL_CERT_DIR", raising=False)


def test_env_bundle_wins(monkeypatch):
    _fresh(monkeypatch)
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent.pem")
    monkeypatch.setitem(sys.modules, "truststore", None)
    ctx = _tls.context()
    assert isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED


def test_truststore_used_when_installed(monkeypatch):
    _fresh(monkeypatch)
    made = []

    class Fake(ssl.SSLContext):
        def __new__(cls, protocol):
            made.append(protocol)
            return super().__new__(cls, protocol)

    monkeypatch.setitem(sys.modules, "truststore", types.SimpleNamespace(SSLContext=Fake))
    assert isinstance(_tls.context(), Fake) and made == [ssl.PROTOCOL_TLS_CLIENT]
    assert _tls.context() is _tls.context()


def test_empty_store_is_topped_up(monkeypatch, tmp_path):
    _fresh(monkeypatch)
    monkeypatch.setitem(sys.modules, "truststore", None)
    loaded = []

    class Empty(ssl.SSLContext):
        def cert_store_stats(self):
            return {"x509_ca": 0}

        def load_verify_locations(self, cafile=None, capath=None, cadata=None):
            loaded.append(cafile)

    monkeypatch.setattr(_tls.ssl, "create_default_context", lambda: Empty(ssl.PROTOCOL_TLS_CLIENT))
    monkeypatch.setattr(_tls, "_fallback_bundle", lambda: "/etc/ssl/cert.pem")
    _tls.context()
    assert loaded == ["/etc/ssl/cert.pem"]

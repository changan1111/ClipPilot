"""Self-signed certificate for LAN HTTPS (uses the system `openssl`). From V3.

`python -m newsedit_core serve --config C --https` makes certs/server.crt and certs/server.key once and serves HTTPS with them.
Install server.crt on each editor's computer to remove the browser's certificate warning (Mac: Keychain Access, "Always Trust";
Windows: double-click it, Install Certificate, Local Machine, Trusted Root Certification Authorities).
"""
from __future__ import annotations

import os
import shutil
import socket
import ssl
import subprocess
import tempfile
from pathlib import Path


def lan_ips() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None):
            if info[0] == socket.AF_INET:
                ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))          # no packet is sent
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    ips.discard("127.0.0.1")
    return sorted(ips)


def cert_paths(cert_dir) -> tuple[Path, Path]:
    d = Path(cert_dir)
    return d / "server.crt", d / "server.key"


def make_cert(cert_dir="./certs", extra_names=(), days: int = 825, force: bool = False) -> tuple[Path, Path]:
    """Create server.crt + server.key valid for localhost, this machine's name and its LAN addresses. Returns (cert, key)."""
    cert, key = cert_paths(cert_dir)
    if not force and cert.exists() and key.exists():
        return cert, key
    ossl = shutil.which("openssl")
    cert.parent.mkdir(parents=True, exist_ok=True)
    host = socket.gethostname().split(".")[0] or "newsedit"
    dns = ["localhost", host, host + ".local"] + [n for n in extra_names if n and not n[0].isdigit()]
    ips = ["127.0.0.1"] + lan_ips() + [n for n in extra_names if n and n[0].isdigit()]
    if not ossl:                                    # Windows has no openssl program: use the cryptography package (in requirements.txt there)
        return _make_cert_cryptography(cert, key, host, dns, ips, days)
    alt = "\n".join([f"DNS.{i + 1} = {d}" for i, d in enumerate(dns)] + [f"IP.{i + 1} = {a}" for i, a in enumerate(ips)])
    conf = f"""[req]
distinguished_name = dn
x509_extensions = v3
prompt = no
[dn]
O = NEWS EDIT STRONG
CN = {host}
[v3]
basicConstraints = CA:FALSE
keyUsage = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = @alt
[alt]
{alt}
"""
    with tempfile.NamedTemporaryFile("w", suffix=".cnf", delete=False) as f:
        f.write(conf)
        cnf = f.name
    try:
        subprocess.run([ossl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", str(days), "-keyout", str(key),
                        "-out", str(cert), "-config", cnf, "-extensions", "v3"], check=True, capture_output=True)
    except subprocess.CalledProcessError as e:
        raise RuntimeError("openssl failed: " + e.stderr.decode(errors="replace")[-300:]) from None
    finally:
        os.remove(cnf)
    os.chmod(key, 0o600)
    return cert, key


def _make_cert_cryptography(cert: Path, key: Path, host: str, dns, ips, days: int) -> tuple[Path, Path]:
    """The same certificate as the openssl route (self-signed, valid for localhost, this machine and its LAN addresses), made in Python."""
    try:
        import datetime
        import ipaddress
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError:
        raise RuntimeError("cannot make the certificate: openssl was not found and the 'cryptography' package is not installed "
                           "(run: python -m pip install -r requirements.txt)") from None
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "CLIPPILOT"), x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
    alt = [x509.DNSName(d) for d in dns]
    for a in ips:
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(a)))
        except ValueError:
            pass
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=days))
         .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
         .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=True, content_commitment=False, data_encipherment=False,
                                      key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
         .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
         .add_extension(x509.SubjectAlternativeName(alt), critical=False)
         .sign(k, hashes.SHA256()))
    key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
    try:
        os.chmod(key, 0o600)
    except OSError:
        pass
    return cert, key


def server_context(cert, key) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert), str(key))
    return ctx

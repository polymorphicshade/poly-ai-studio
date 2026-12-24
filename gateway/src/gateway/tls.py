"""A self-signed certificate for HTTPS on the local network. Browsers only allow the microphone over HTTPS."""

from __future__ import annotations

import datetime
import ipaddress
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _name(text: str) -> x509.GeneralName:
    try:
        return x509.IPAddress(ipaddress.ip_address(text))
    except ValueError:
        return x509.DNSName(text)


def certificate(folder: Path, names: list[str]) -> tuple[Path, Path]:
    """The certificate and key in ``folder``: your own if you put them there, else made for ``names``.

    A generated one is replaced when the names change or it is about to expire.
    """
    cert_file, key_file, made_for = folder / "server.crt", folder / "server.key", folder / ".generated-for"
    names = list(dict.fromkeys(["localhost", "127.0.0.1", *names]))
    if cert_file.is_file() and key_file.is_file():
        if not made_for.is_file():
            return cert_file, key_file
        expires = x509.load_pem_x509_certificate(cert_file.read_bytes()).not_valid_after_utc
        if made_for.read_text() == ",".join(names) and expires > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30):
            return cert_file, key_file

    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "AI Studio")])
    cert = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=820))  # iOS and macOS refuse more than 825
        .add_extension(x509.SubjectAlternativeName([_name(n) for n in names]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(key, hashes.SHA256())
    )
    folder.mkdir(parents=True, exist_ok=True)
    key_file.touch(mode=0o600)
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    made_for.write_text(",".join(names))
    return cert_file, key_file

"""A second, encrypted address so phones on the same network can open the station's pages.

The computer itself keeps using its plain local address, so nothing changes there.
"""
import ipaddress
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone

from werkzeug.serving import WSGIRequestHandler, make_server

from . import config

CERTIFICATE, KEY = 'phone-station.crt', 'phone-station.key'


def addresses():
    """This computer's addresses on private networks, the one in use first."""
    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(('10.255.255.255', 1))  # Only chooses a route; nothing is sent.
            found.append(probe.getsockname()[0])
        except OSError:
            pass
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    usable = []
    for text in found:
        address = ipaddress.ip_address(text)
        if address.is_private and not address.is_loopback and not address.is_link_local and text not in usable:
            usable.append(text)
    return usable


def certificate(hosts, now=None):
    """Return (certificate file, key file) valid for these addresses, making a new one when needed."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = now or datetime.now(timezone.utc)
    wanted = {ipaddress.ip_address(host) for host in hosts}
    certificate_file, key_file = config.DATA_DIR / CERTIFICATE, config.DATA_DIR / KEY
    try:
        old = x509.load_pem_x509_certificate(certificate_file.read_bytes())
        names = old.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)
        key = serialization.load_pem_private_key(key_file.read_bytes(), None)
        if wanted <= set(names) and old.not_valid_before_utc <= now and old.not_valid_after_utc > now + timedelta(days=7) \
                and key.public_key() == old.public_key():
            return certificate_file, key_file
    except (OSError, ValueError, x509.ExtensionNotFound):
        pass
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Mess station')])
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(host) for host in sorted(wanted)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    certificate_file.write_bytes(made.public_bytes(serialization.Encoding.PEM))
    return certificate_file, key_file


class PatientContext(ssl.SSLContext):
    """Leaves the encryption greeting to each connection's own thread.

    Otherwise one phone that connects and says nothing would block everyone else.
    """
    def wrap_socket(self, sock, *args, **options):
        if options.get('server_side'):
            options['do_handshake_on_connect'] = False
        return super().wrap_socket(sock, *args, **options)


def secure_context(certificate_file, key_file):
    context = PatientContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certificate_file, key_file)
    return context


class Handler(WSGIRequestHandler):
    timeout = 60  # Seconds a silent connection may stay open


class PhoneServer:
    def __init__(self, app, hosts, port=None, listen='0.0.0.0'):
        self.server = make_server(listen, config.PHONE_PORT if port is None else port, app, threaded=True,
                                  request_handler=Handler, ssl_context=secure_context(*certificate(hosts)))
        self.server.daemon_threads = True
        self.port = self.server.port
        self.thread = threading.Thread(target=self.server.serve_forever, name='PhoneServer', daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

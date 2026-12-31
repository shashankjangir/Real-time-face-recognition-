"""The encrypted address for phones."""
import socket
import ssl
import tempfile
import unittest
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src import config, phones


def hello(environ, start_response):
    start_response('200 OK', [('Content-Type', 'text/plain')])
    return [environ['wsgi.url_scheme'].encode()]


class PhoneTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, 'DATA_DIR', folder))

    def test_only_private_network_addresses_are_offered(self):
        listed = ['127.0.0.1', '169.254.3.4', '8.8.8.8', '192.168.1.7', '192.168.1.7', '10.1.2.3']
        with patch.object(phones.socket, 'gethostbyname_ex', return_value=('pc', [], listed)):
            offered = phones.addresses()
        self.assertTrue({'192.168.1.7', '10.1.2.3'} <= set(offered))
        self.assertFalse({'127.0.0.1', '169.254.3.4', '8.8.8.8'} & set(offered))
        self.assertEqual(len(offered), len(set(offered)))

    def test_certificate_is_kept_until_it_no_longer_fits(self):
        now = datetime.now(timezone.utc)
        first = phones.certificate(['192.168.1.7'], now)[0].read_bytes()
        self.assertEqual(phones.certificate(['192.168.1.7'], now)[0].read_bytes(), first)
        other = phones.certificate(['192.168.1.8'], now)[0].read_bytes()
        self.assertNotEqual(other, first)
        self.assertNotEqual(phones.certificate(['192.168.1.8'], now + timedelta(days=360))[0].read_bytes(), other)
        (config.DATA_DIR / phones.KEY).write_bytes(b'damaged')
        phones.secure_context(*phones.certificate(['192.168.1.8'], now))

    def test_phones_connect_encrypted_even_while_another_says_nothing(self):
        server = phones.PhoneServer(hello, ['127.0.0.1'], port=0, listen='127.0.0.1').start()
        self.addCleanup(server.stop)
        trusted = ssl.create_default_context(cafile=str(config.DATA_DIR / phones.CERTIFICATE))
        trusted.verify_flags &= ~ssl.VERIFY_X509_STRICT
        with socket.create_connection(('127.0.0.1', server.port)):  # Connects and stays silent.
            answer = urllib.request.urlopen(f'https://127.0.0.1:{server.port}/', context=trusted, timeout=5).read()
        self.assertEqual(answer, b'https')
        with self.assertRaises(OSError):
            urllib.request.urlopen(f'http://127.0.0.1:{server.port}/', timeout=5)


if __name__ == '__main__':
    unittest.main()

"""Logins, roles, and protection against guessing and other websites."""
import importlib
import re
import unittest
from unittest.mock import patch

from src import auth, config
from src.auth import AccountError
from helpers import memory_db, sign_in

web = importlib.import_module('src.app')
PASSWORD = 'a long test phrase'


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.db = memory_db(self)
        self.init = self.enterContext(patch.object(web, 'initialize_pipeline'))
        self.enterContext(patch.object(web, 'get_db_manager', return_value=self.db))
        self.enterContext(patch.object(web, 'db_manager', self.db))
        self.enterContext(patch.object(auth, 'limiter', auth.LoginLimiter()))
        self.client = web.app.test_client()
        self.client.environ_base['HTTP_X_STATION'] = '1'

    def login(self, username='boss', password=PASSWORD):
        return self.client.post('/api/login', json=dict(username=username, password=password))

    def routes(self):
        for rule in web.app.url_map.iter_rules():
            if rule.endpoint != 'static':
                url = re.sub('<int:[a-z_]+>', '1', rule.rule)
                for method in rule.methods - {'HEAD', 'OPTIONS'}:
                    yield rule.endpoint, method, url

    def test_every_address_needs_the_right_login(self):
        staff, visitor = web.app.test_client(), web.app.test_client()
        sign_in(staff, self.db, 'staff')
        visitor.environ_base['HTTP_X_STATION'] = '1'
        for endpoint, method, url in self.routes():
            with self.subTest(method=method, url=url):
                if endpoint not in auth.PUBLIC:
                    self.assertIn(visitor.open(url, method=method).status_code, (302, 401))
                    if endpoint not in auth.STAFF:
                        self.assertEqual(staff.open(url, method=method).status_code, 403)
        self.init.assert_not_called()
        self.assertEqual(visitor.get('/health').get_json(), {'status': 'healthy'})

    def test_staff_cannot_open_admin_pages_but_can_open_theirs(self):
        sign_in(self.client, self.db, 'staff')
        for url in ('/people', '/accounts', '/settings', '/reports'):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403)
            self.assertIn(b'Only admins', response.data)
        page = self.client.get('/history')
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(b'href="/people"', page.data)
        self.assertNotIn(b'/api/csv', page.data)
        self.assertEqual(self.client.get('/account').status_code, 200)

    def test_admin_pages_render(self):
        sign_in(self.client, self.db)
        for url in ('/history', '/people', '/reports', '/accounts', '/account', '/staff', '/door', '/settings'):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_login_and_logout(self):
        self.assertEqual(self.client.get('/').headers['Location'], '/login')
        self.assertIn(b'accounts.py', self.client.get('/login').data)
        self.db.accounts.add('Boss', PASSWORD, 'admin')
        self.assertNotIn(b'accounts.py', self.client.get('/login').data)
        self.assertEqual(self.login(password='wrong').status_code, 401)
        response = self.login('BOSS')
        self.assertEqual(response.status_code, 200)
        cookie = response.headers['Set-Cookie']
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Strict', cookie)
        self.assertEqual(self.client.get('/').headers['Location'], '/staff')
        token = self.client.get_cookie(auth.COOKIE).value
        self.assertEqual(self.client.post('/api/logout').status_code, 200)
        self.assertIsNone(self.db.accounts.logged_in(token), 'the login must end on the station too')

    def test_login_expires(self):
        sign_in(self.client, self.db)
        now = __import__('time').time()
        with patch('src.auth.time.time', return_value=now + config.LOGIN_HOURS * 3600 + 1):
            self.assertEqual(self.client.get('/api/accounts').status_code, 401)

    def test_guessing_is_slowed_even_with_the_right_password(self):
        self.db.accounts.add('boss', PASSWORD, 'admin')
        for _ in range(config.LOGIN_MAX_FAILURES):
            self.assertEqual(self.login(password='wrong').status_code, 401)
        self.assertEqual(self.login().status_code, 429)

    def test_other_websites_cannot_act(self):
        sign_in(self.client, self.db)
        json = dict(name='Eve', roll_number='E1')
        self.assertEqual(self.client.post('/api/people', json=json, headers={'Origin': 'https://evil.example'}).status_code, 403)
        del self.client.environ_base['HTTP_X_STATION']
        self.assertEqual(self.client.post('/api/people', json=json).status_code, 403)
        self.assertEqual(self.db.people.search()[1], 0)

    def test_password_change_and_disabling_end_logins(self):
        self.db.accounts.add('boss', PASSWORD, 'admin')
        staff = self.db.accounts.add('asha', PASSWORD, 'staff')
        token = self.db.accounts.start_login(staff)
        self.db.accounts.set_password(staff, PASSWORD + '2')
        self.assertIsNone(self.db.accounts.logged_in(token))
        self.assertIsNone(self.db.accounts.check('asha', PASSWORD))
        token = self.db.accounts.start_login(staff)
        self.db.accounts.set_active(staff, False)
        self.assertIsNone(self.db.accounts.logged_in(token))
        self.assertIsNone(self.db.accounts.check('asha', PASSWORD + '2'))

    def test_last_admin_cannot_be_disabled(self):
        admin = self.db.accounts.add('boss', PASSWORD, 'admin')
        with self.assertRaisesRegex(AccountError, 'only active admin'):
            self.db.accounts.set_active(admin, False)
        self.assertTrue(self.db.accounts.exist())

    def test_weak_details_are_refused(self):
        for username, password, role in (('ab', PASSWORD, 'admin'), ('boss', 'short', 'admin'), ('boss', PASSWORD, 'owner'),
                                         ('longusername', 'LongUsername', 'staff'), (None, PASSWORD, 'staff'), ('boss', None, 'staff')):
            with self.assertRaises(AccountError):
                self.db.accounts.add(username, password, role)

    def test_changes_are_recorded_with_the_person_who_made_them(self):
        sign_in(self.client, self.db, username='boss')
        self.client.post('/api/people', json=dict(name='Asha', roll_number='A1'))
        self.client.put('/api/people/1/pin', json=dict(pin='4826'))
        self.client.post('/api/accounts', json=dict(username='helper', password=PASSWORD, role='staff'))
        with self.db.pool.get_connection() as conn:
            rows = [tuple(row) for row in conn.execute('SELECT username, action, target, detail FROM audit_log')]
        self.assertEqual(rows, [('boss', 'added person', 'A1', None), ('boss', 'set PIN for', 'A1', None),
                                ('boss', 'added account', 'helper', 'staff')])

    def test_network_access_needs_https(self):
        with patch.object(config, 'WEB_HOST', '0.0.0.0'), patch.object(web.app, 'run') as run, self.assertRaises(SystemExit):
            web.run_server()
        run.assert_not_called()


if __name__ == '__main__':
    unittest.main()

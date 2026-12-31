"""The one-click start: first admin, already running, and a busy port."""
import contextlib
import importlib.util
import io
import socket
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from helpers import memory_db

spec = importlib.util.spec_from_file_location('station_start', Path(__file__).resolve().parents[1] / 'scripts' / 'start.py')
start = importlib.util.module_from_spec(spec)
spec.loader.exec_module(start)


class StartTests(unittest.TestCase):
    def run_main(self, *arguments, **patches):
        with contextlib.redirect_stdout(io.StringIO()) as output, patch.object(start.webbrowser, 'open') as browser:
            with contextlib.ExitStack() as stack:
                for name, value in patches.items():
                    stack.enter_context(patch.object(start, name, value))
                code = start.main(arguments)
        return code, output.getvalue(), browser

    def test_already_running_only_opens_the_browser(self):
        code, _, browser = self.run_main(answering=Mock(return_value=True), is_station=Mock(return_value=True))
        self.assertEqual(code, 0)
        browser.assert_called_once_with(start.ADDRESS)

    def test_another_program_on_the_port_is_reported(self):
        with socket.socket() as other:
            other.bind(('127.0.0.1', 0))
            other.listen()
            with patch.object(start.config, 'WEB_PORT', other.getsockname()[1]):
                self.assertTrue(start.answering())
        code, output, browser = self.run_main(answering=Mock(return_value=True), is_station=Mock(return_value=False))
        self.assertEqual(code, 1)
        self.assertIn('Another program', output)
        browser.assert_not_called()

    def test_missing_models_are_explained(self):
        code, output, _ = self.run_main(answering=Mock(return_value=False), face_model=Mock(problem=Mock(return_value='The face models are missing.')))
        self.assertEqual(code, 1)
        self.assertIn('models are missing', output)

    def test_phone_start_explains_what_is_missing(self):
        running = Mock(side_effect=lambda port=None: port is None)
        code, output, _ = self.run_main('--phones', answering=running, is_station=Mock(return_value=True))
        self.assertEqual((code, 'without phone access' in output), (1, True))
        ready = Mock(problem=Mock(return_value=None))
        code, output, _ = self.run_main('--phones', answering=Mock(return_value=False), face_model=ready, phones=Mock(addresses=Mock(return_value=[])))
        self.assertEqual((code, 'not connected to a network' in output), (1, True))

    def test_first_admin_is_asked_until_it_works(self):
        db = memory_db(self)
        with patch.object(start, 'get_db_manager', return_value=db), patch.object(start, 'close_db_manager'), patch.object(start.accounts, 'main', side_effect=[1, 0]) as add, \
                patch('builtins.input', side_effect=['', 'x', 'boss']), contextlib.redirect_stdout(io.StringIO()):
            start.first_admin()
            self.assertEqual(add.call_args.args[0], ['add', 'boss', '--role', 'admin'])
            db.accounts.add('boss', 'a long test phrase', 'admin')
            start.first_admin()
        self.assertEqual(add.call_count, 2)


if __name__ == '__main__':
    unittest.main()

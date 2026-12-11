import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import accounts
import app
import sessions


class PolicyTest(unittest.TestCase):
    def test_policy_validation(self):
        with patch.dict(os.environ, {'PASSWORD_MIN_LENGTH': '4', 'ALLOW_EMPTY_PASSWORDS': 'false'}):
            with self.assertRaises(ValueError):
                accounts.password_hash('')
            with self.assertRaises(ValueError):
                accounts.password_hash('abc')
            encoded = accounts.password_hash('abcd')
        with patch.dict(os.environ, {'PASSWORD_MIN_LENGTH': '12', 'ALLOW_EMPTY_PASSWORDS': 'true'}):
            self.assertTrue(accounts.verify('abcd', encoded))
            self.assertTrue(accounts.verify('', accounts.password_hash('')))
            with self.assertRaises(ValueError):
                accounts.password_hash('short')
        with patch.dict(os.environ, {'PASSWORD_MIN_LENGTH': 'bad'}):
            with self.assertRaises(ValueError):
                accounts.password_policy()

    def test_explicit_clear_and_named_blank_login(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {'PASSWORD_MIN_LENGTH': '4', 'ALLOW_EMPTY_PASSWORDS': 'true'}),
        ):
            app.DATA = Path(tmp)
            app.USER = 'admin'
            app.PASSWORD = 'admin-password'
            app.init()
            with app.connect() as c:
                admin = dict(c.execute('SELECT * FROM users').fetchone())

            def act(d):
                with app.connect() as c:
                    return accounts.action(c, d, admin)

            act({'action': 'user', 'username': 'test', 'role': 'editor', 'password': 'abcd'})
            act({'action': 'user', 'id': 2, 'username': 'test', 'role': 'editor', 'password': ''})
            with app.connect() as c:
                self.assertTrue(
                    accounts.verify(
                        'abcd',
                        c.execute('SELECT password_hash FROM users WHERE id=2').fetchone()[0],
                    )
                )
            act(
                {
                    'action': 'user',
                    'id': 2,
                    'username': 'test',
                    'role': 'editor',
                    'password': '',
                    'clear_password': '1',
                }
            )
            with app.connect() as c:
                self.assertTrue(sessions.login(c, 'test', ''))
                self.assertIsNone(sessions.login(c, 'test', 'wrong'))
            with patch.dict(os.environ, {'ALLOW_EMPTY_PASSWORDS': 'false'}):
                with self.assertRaises(ValueError):
                    act(
                        {
                            'action': 'user',
                            'id': 2,
                            'username': 'test',
                            'role': 'editor',
                            'clear_password': '1',
                        }
                    )
                # Existing credentials are intentionally unaffected by policy changes.
                with app.connect() as c:
                    self.assertTrue(sessions.login(c, 'test', ''))


if __name__ == '__main__':
    unittest.main()

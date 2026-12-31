"""Create and repair station logins from the station itself.

    python accounts.py add NAME --role admin
    python accounts.py password NAME
    python accounts.py list
"""
import argparse
import getpass
import sys

from src.auth import AccountError
from src.database import close_db_manager, get_db_manager


def new_password():
    password = getpass.getpass('New password: ')
    if getpass.getpass('Repeat it: ') != password:
        raise AccountError('The two passwords differ.')
    return password


def main(argv=None):
    parser = argparse.ArgumentParser(description='Manage station logins')
    commands = parser.add_subparsers(dest='command', required=True)
    add = commands.add_parser('add', help='Create a login')
    add.add_argument('username')
    add.add_argument('--role', choices=('admin', 'staff'), required=True)
    commands.add_parser('password', help='Set a new password').add_argument('username')
    commands.add_parser('list', help='Show all logins')
    args = parser.parse_args(argv)
    accounts = get_db_manager().accounts
    try:
        if args.command == 'add':
            accounts.add(args.username, new_password(), args.role)
            accounts.record('(station)', 'added account', args.username.strip().lower(), args.role)
            print(f'[OK] {args.username} can now sign in as {args.role}.')
        elif args.command == 'password':
            user = next((user for user in accounts.all() if user['username'] == args.username.strip().lower()), None)
            if user is None:
                raise AccountError('No such account.')
            accounts.set_password(user['id'], new_password())
            accounts.record('(station)', 'reset password', user['username'])
            print(f"[OK] Password changed for {user['username']}.")
        else:
            for user in accounts.all():
                print(f"{user['username']:<32} {user['role']:<6} {'active' if user['active'] else 'disabled'}")
        return 0
    except AccountError as exc:
        print(f'[ERROR] {exc}', file=sys.stderr)
        return 1
    finally:
        close_db_manager()


if __name__ == '__main__':
    sys.exit(main())

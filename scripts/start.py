"""Start the station and open it in the browser. "Start Dashboard.cmd" runs this.

With --phones it also opens an encrypted address for phones on the same network.
"""
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import accounts  # noqa: E402
from src import config, face_model, phones  # noqa: E402
from src.database import close_db_manager, get_db_manager  # noqa: E402

ADDRESS = f'http://127.0.0.1:{config.WEB_PORT}'


def answering(port=None):
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(('127.0.0.1', port or config.WEB_PORT)) == 0


def is_station():
    """Whether what answers on our port is this station."""
    try:
        with urllib.request.urlopen(ADDRESS + '/health', timeout=15) as response:
            body = response.read(10_000)
    except urllib.error.HTTPError as exc:
        body = exc.read(10_000)  # A station without a camera answers with an error status.
    except OSError:
        return False
    try:
        return json.loads(body).get('status') in ('healthy', 'unhealthy')
    except (ValueError, AttributeError):
        return False


def open_when_ready():
    for _ in range(240):
        if answering():
            webbrowser.open(ADDRESS)
            return
        time.sleep(.5)


def first_admin():
    """Ask for an admin until there is one. The password is typed here and never shown."""
    try:
        exists = get_db_manager().accounts.exist()
    finally:
        close_db_manager()
    if exists:
        return
    print('No admin account yet. Create one now.')
    print(f'The password needs at least {config.PASSWORD_MIN_LENGTH} characters and stays hidden while you type.\n')
    while True:
        name = input('Username for the admin: ').strip()
        if name and accounts.main(['add', name, '--role', 'admin']) == 0:
            print()
            return
        print('Please try again.\n')


def show_phone_address(hosts):
    import segno
    address = f'https://{hosts[0]}:{config.PHONE_PORT}'
    print('PHONES: connect to the same Wi-Fi, then scan this code or type the address.\n')
    segno.make(address, error='m').terminal(compact=True)
    print('\n   ', address)
    for other in hosts[1:]:
        print(f'    If that does not open, try https://{other}:{config.PHONE_PORT}')
    print('\n- The phone warns that the connection is not private, because this PC made its own certificate.')
    print('  Continue only if the address is exactly the one above.')
    print('- If Windows asks about the firewall, allow private networks only.\n')


def main(argv=None):
    for_phones = '--phones' in (sys.argv[1:] if argv is None else argv)
    if answering():
        if is_station():
            if for_phones and not answering(config.PHONE_PORT):
                print('The station is running without phone access. Stop it with Ctrl+C in its window, then start this file again.')
                return 1
            print('The station is already running. Opening it in the browser.')
            webbrowser.open(ADDRESS)
            return 0
        print(f'[ERROR] Another program is using port {config.WEB_PORT}. Close it and try again.')
        return 1
    if face_model.problem():
        print('[ERROR]', face_model.problem())
        return 1
    hosts = phones.addresses() if for_phones else []
    if for_phones and not hosts:
        print('[ERROR] This PC is not connected to a network. Connect it to Wi-Fi or a phone hotspot, then try again.')
        return 1
    if for_phones and answering(config.PHONE_PORT):
        print(f'[ERROR] Another program is using port {config.PHONE_PORT}. Close it and try again.')
        return 1
    first_admin()
    if hosts:
        show_phone_address(hosts)
    print('Starting. The browser opens by itself in a moment.')
    print('Keep this window open. To stop: press Ctrl+C here and wait until it says it has stopped.\n')
    threading.Thread(target=open_when_ready, daemon=True).start()
    from src.app import run_server
    run_server(hosts)
    print('\nThe station has stopped. Eject the drive in Windows before you unplug it.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        print('\nStopped.')
        sys.exit(1)

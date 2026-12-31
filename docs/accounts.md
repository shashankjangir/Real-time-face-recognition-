# Logins and network access

[Back to the project](../README.md)

## First admin

Stop the station, then run this on the station itself and type a password twice:

```bash
python accounts.py add yourname --role admin
```

There is no default account. Until an admin exists, nobody can open the station.
If a password is forgotten, run `python accounts.py password yourname`. Anyone who can
run commands on the station can do this, so protect its operating system login too.

## Roles

| | Staff | Admin |
| --- | --- | --- |
| Live view, history, finding people and their photo | Yes | Yes |
| Approve people at the door, accept guest coupons, sell and charge student coupons, cancel a wrong meal | Yes | Yes |
| Rebates, corrections, meal files, fees, meal times, semester close | No | Yes |
| Add, change, close, delete and import people; faces and PINs | No | Yes |
| Export history as CSV | No | Yes |
| Manage accounts | No | Yes |

Every address needs a login except the sign-in page, its styles and `/health`, which tells
visitors only whether the station works. An address missing from the staff list in
`src/auth.py` is open to admins only.

- The door screen has its own login that can show only the door. See [the mess station](mess.md).
- A login lasts 12 hours. Changing a password or disabling an account ends its logins at once.
- Five wrong passwords from one address block that account from there for 5 minutes.
- Changes made by admins are stored in the `audit_log` table with the username.

## Opening the station to other devices

**Phones on Windows:** use `Start Dashboard for Phones.cmd`, which does all of this by itself. See
[running from a drive](../portable/README.md).

By default only the station's own browser can connect. Passwords and faces must not travel
unprotected, so any other address needs a certificate. For a private network:

```bash
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -keyout data/station.key -out data/station.crt \
  -subj "/CN=station" -addext "subjectAltName=IP:<station address>"
export WEB_HOST=0.0.0.0 TLS_CERTIFICATE=data/station.crt TLS_KEY=data/station.key
python app.py
```

Then open `https://<station address>:5000`. Browsers warn about a certificate you made
yourself. Compare its fingerprint with the station's before accepting it, or use a
certificate from your organisation. Do not open the station to the internet.

# Local application data

SQLite databases, WAL/SHM sidecars and logs live here.
These generated files are excluded from Git; keep backups locally.

Stop the service with Ctrl+C before copying `faces.db`. While it runs, or after a power
cut, recent records may exist only in `faces.db-wal`, so copying `faces.db` alone can lose
them. `encodings.pkl` is an unused copy of face data from older versions.

`backups/` holds the copy made before a database is converted to a newer version. It
contains face data; delete it once the converted station looks right.

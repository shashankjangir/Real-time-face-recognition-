# Run the station from this drive

Double-click **Start Dashboard.cmd** in the project folder. It works on any 64-bit Windows 10 or
11 PC with a webcam, from any drive letter, without installing anything or using the internet.

`python/` is a standalone Python 3.14 with the packages from `requirements.txt` and the four
Microsoft runtime files that fresh PCs may lack. It is about 1 GB on this drive and not in Git.

## Phones

**Start Dashboard for Phones.cmd** does the same and also opens an encrypted address for phones on
the same Wi-Fi. Scan the code it shows, accept the certificate warning if the address matches,
and sign in. The camera stays the one on the PC.

- Windows asks about the firewall once per PC. Allow private networks only. If you refused, open
  "Allow an app through Windows Firewall" and tick Python for private networks.
- College or guest Wi-Fi often keeps devices apart. Connect the PC to your phone's hotspot instead.
- Everyone on that network can reach the sign-in page, so use good passwords and stop the
  station when you are done. Use the normal start file when no phone is needed.

## Good to know

- After changing `requirements.txt`: `portable\python\python.exe -m pip install -r requirements.txt`
- Use one PC at a time. Stop with Ctrl+C and eject the drive before unplugging it, or the last
  records can be lost.
- **The drive holds faces, PINs and meal records.** Turn on BitLocker To Go or keep it locked away,
  and keep a backup: set `BACKUP_DIR` as described in [the mess guide](../docs/mess.md).
- Raspberry Pi uses its own setup, see [the Pi guide](../docs/raspberry-pi-setup.md).

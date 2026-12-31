# Screen design

A quiet station monitor in the style of the SURGE 090 console: light grey page, white rounded
cards, blue buttons. Approved mock-ups: [mockups/station-screens.html](mockups/station-screens.html).

## Rules

- **Colours live only in the `:root` block of `src/static/station.css`.** Green and red mean a
  decision, and always come with a word. Amber means waiting or a warning. Blue is for actions.
- Text contrast is at least 4.5 to 1. Check again after changing a colour.
- Inter is bundled. Numbers use the device's fixed-width font. Nothing loads from the internet.
- Touch targets are at least 44 px, and 64 px for the main buttons at the door.
- Movement is limited to a small press effect and the quality bar, and is off when the device
  asks for less motion. This keeps the Raspberry Pi free for recognition.
- The door screen never shows roll numbers, photos of others or history.

## Pages

| Page | Files | Who |
| --- | --- | --- |
| Door | `door.html`, `door.js`, `speech.js` | Door screen |
| Staff, History | `staff.*`, `history.*` | Staff and admins |
| People, Reports, Settings, Accounts | `people.*`, `reports.html`, `settings.*`, `accounts.*` | Admins |
| Sign in, My account | `login.html`, `account.html`, `accounts.js` | Everyone |

`base.html` holds the menu. `station.js` holds shared helpers; its `el` function builds
elements from data as text, so a name can never become page code.

## States to check after a change

| Page | States |
| --- | --- |
| Door | Ready, checking, meal, already eaten, rebate, mess closed, not recognised, two people, being enrolled, not saved, PIN pad, camera off, camera lost, station not answering |
| Staff | Nobody yet, mess closed, someone at the door, call for staff, camera lost |
| People | Nobody enrolled, capturing, looks like someone else, saved, meals, closed account, import errors |

Check the door at 800x480 (7-inch Pi screen), 1280x800 and upright, and the other pages at
1280x800 and 390 px wide. Include a very long name.

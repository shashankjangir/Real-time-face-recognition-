# IIT Delhi mess system: full plan

Status: phases 1, 3, 4, 5 and 6 are built. Phase 2 is on hold, and phase 7 is the trial. Written 28 December 2026.

One station recognises a person, opens the door, records the meal and marks
attendance. Fees can then be calculated from meals actually eaten.

Items marked **(my choice)** were not decided by the project owner and can change.

**Size:** start with a small group, but build and test everything for 1,000 people.

**On hold until the owner says so:** the face dataset download, the fee rules and rates,
and the launch items in section 6. Work continues without them.

**Changed after the first build:** check-ins work only while a meal is being served, and enrolled
people never need coupons for meals. They can pay for extras from prepaid 500-rupee booklets. Staff can accept a paper coupon from a guest during a meal. Snacks (17:00-18:00 to start) are a free session open to everyone. This replaces row 5 and every other mention of coupons below. Current
behaviour is in [the mess station guide](mess.md).

## 1. Rules

### At the door

Checks run in this order. The first one that applies decides the result.

| # | Situation | Door | Record | Door screen |
| --- | --- | --- | --- | --- |
| 1 | Records cannot be saved | Closed | Written to the log file | "Please see staff" |
| 2 | Not recognised | Closed | Attempt, with one photo | "Move closer", then PIN or Call staff |
| 3 | Account closed | Closed | Attempt | "Please see staff" |
| 4 | On rebate today | Closed | Attempt | "Rebate active until 12 Jan" |
| 5 | Outside meal times | Opens after staff press "Coupon received" | Coupon meal | "Give your coupon to staff" |
| 6 | Already eaten this meal | Opens | Repeat visit, no meal | "Already eaten" |
| 7 | First time this meal | Opens | Meal and attendance | "Alice, meal counted" |

- Meal times to start: breakfast 7:30-9:30, lunch 12:00-14:30, dinner 19:30-21:30.
  Admins can change them; past records do not change.
- A coupon never buys a second meal within the same meal time.
- Attendance is one mark per meal and uses the same record as the meal.
- One arrival is one event. The station is ready for the same person again only after
  they have been out of view for 3 seconds **(my choice)**. This replaces today's
  behaviour, where the door action and a log row repeat on every frame.
- With several people in view, only the nearest (largest) face is checked. If the two
  largest are almost the same size, the screen asks for one person at a time **(my choice)**.
- The door is simulated until a lock is connected, and the screens say so.

### Backup when a face is not recognised

1. Try again, with a tip such as "Move closer".
2. Roll number and 4-digit PIN. Five wrong tries lock that PIN for 5 minutes **(my choice)**.
3. Staff find the person, compare the photo and approve. The record keeps the staff name.

All three follow the same rules, so none can bypass a rebate or give a second meal.

### Rebates

- A rebate has a person, first day, last day, reason and the admin who entered it.
- During a rebate the person cannot eat, by face, PIN, staff approval or coupon.
- Only an admin can end one early. It cannot be backdated over a meal already eaten.
- A rebate pauses the person. Their face data and history stay.

### Leaving permanently

This is separate from a rebate. The account is closed at once, the final meal file is
exported, then the face data, photo and PIN are deleted. Meal records stay until the
semester is closed, because the final fee depends on them.

### Fees

The new idea is to charge only for meals eaten, instead of charging every day.

- Rates are not known yet. The admin screen will hold them, each with a start date:
  a price for each meal, and an optional fixed charge.
- Until rates are entered, reports show meal counts only. No amount is ever guessed.
- `fee = breakfasts x rate + lunches x rate + dinners x rate + fixed charge`
- Paper coupons are shown separately and not added, as they are already paid for.
- A report compares the old and new rule for the same month, once the old rule is entered.
- If fees depend only on meals eaten, a rebate no longer lowers the fee, since a missed
  meal already costs nothing. It would still block entry, and would still matter if there
  is a fixed charge. The mess authority needs to decide this.

### A file for every person

One Excel file per person, named by roll number, created from the database when needed:

| Date | Breakfast | Lunch | Dinner | Coupon | Note |
| --- | --- | --- | --- | --- | --- |
| 5 Jan | 08:12 | 12:41 | - | - | |
| 6 Jan | Rebate | Rebate | Rebate | - | Rebate 6-12 Jan |
| 13 Jan | 08:05 | - | 20:10 (staff) | 17:20 | Dinner corrected |

- Every day appears, including days with no meals. Totals are at the bottom, and the fee
  is added once rates exist.
- Admins can download one person, or everyone for a month as a zip.
- The database is the real record. Editing a downloaded file changes nothing.
- Mistakes are fixed by an admin adding a correction with a reason. The original record
  is never overwritten, so a fee dispute can be traced.

### Photos

| Photo | Why | Kept |
| --- | --- | --- |
| Enrollment | Staff compare it with the live face | Until the semester closes or the person leaves |
| Failed attempt (possible intruder) | Security review | 30 days **(my choice)** |
| Counted meal, small | Finds photo tricks and settles fee disputes | 7 days **(my choice)** |

- A failed attempt saves one photo per arrival after about 3 seconds, not one per frame.
- **Limit:** someone holding up a student's photo is recognised as that student, so they
  do not appear as a failed attempt. Staff comparison and the counted-meal photo are what
  catch this. Staff can press "Not this person", which cancels the meal and saves the photo.
- Photos need a login, are never served from a public address and never enter Git.
- The owner states that consent exists for this security use. Keep the written approval
  with the mess records, and check it covers **fee calculation** and **photos of
  unrecognised people**, not only security.

### Closing a semester

An admin closes the semester: export all files, confirm the exports open, then clear faces,
photos and records. It never runs by itself. The system reminds admins at 6 months, so
unpaid fees are not deleted by accident.

## 2. Accuracy and indexing

Indexing makes finding a record faster. The database already uses it, and new tables will
too. It does not make recognition more accurate.

Speed is not the problem. Measured on the development laptop, comparing one face with
1,000 stored faces takes about 0.08 ms, and with 5,000 about 2 ms. Finding and encoding a
face takes far longer, at roughly 170 ms for encoding. A special face index is not needed.

The problem is mix-ups, because each face is compared with everyone. As an illustration,
assuming independent comparisons:

| Chance of a wrong match with one person | Chance of a wrong match among 1,000 |
| --- | --- |
| 1 in 1,000 | 63% |
| 1 in 10,000 | 10% |
| 1 in 100,000 | 1% |

These are not measurements of this system. A wrong match now also charges the wrong person,
so accuracy must be measured before fees are based on it.

**Improvements to build:**

1. Store 3 to 5 captures per person, for example with and without glasses. The gap to the
   next closest match is measured between different people, not between one person's captures.
2. Two station modes: **face only**, and **roll number plus face**. The second compares
   with one person only, which avoids the table above.
3. Warn during enrollment if a face is close to someone already enrolled.

**Measuring without a Pi or volunteers:** use a public face dataset with about 1,000
people, enrolling one photo and testing with another, plus people who are not enrolled.
This needs a download that the owner must approve. It gives an early warning only, because
those photos differ from mess lighting, the mess camera and IIT Delhi students.

**Pass mark for face only (my choice):** wrong person in fewer than 1 in 1,000 check-ins,
unenrolled person accepted in fewer than 1 in 1,000 attempts, and at least 95% of enrolled
people recognised. If it fails, use roll number plus face. Showing under 1 in 1,000 with
reasonable confidence needs about 3,000 error-free trials of each kind.

## 3. Screens

Style follows SURGE 090: light grey page, white rounded cards, blue buttons, Inter for text
and a fixed-width font for numbers. Green and red are used only for decisions, always with
words. Small press and status animations, switched off for reduced motion. The glass bar,
ticker and moving headline are left out to keep the Pi free.

**Door, `/door`, touchscreen.** Camera on the left with a face guide. Result on the right
for about 3 seconds, then ready again. "Use PIN" and "Call staff" always visible. Speaks the
person's name. Shows no roll numbers, photos or history. Buttons at least 56 px.

**Staff, `/staff`, laptop.** Live face beside the enrolled photo, with "Not this person".
Waiting list for approvals and coupons. People search. Today's counts for each meal.
Recent failed attempts.

**Admin, `/admin`, laptop.** People and enrollment, rebates, meal times, fee rates, reports,
corrections, staff accounts, semester close, and station health with speed measurements.

| State | What each screen shows |
| --- | --- |
| Loading | Fixed layout with "Connecting" |
| Empty | What is missing and the next step, such as "Import your list" |
| Error | What failed and what to do. "Reconnect" only when it can help |
| Partial | Camera down: PIN, staff approval and history still work, clearly labelled |
| Success | Name and result, or "Saved" with the next action |
| Permission | Login page, or "Only admins can do this" |

## 4. Technical design

Keep Flask, SQLite, the camera code and the recognition engine. Add one small library,
`openpyxl`, for Excel files. Do not add a frontend framework. How to use the finished parts is in [the mess station guide](mess.md).

### New tables

| Table | Holds | Important rule |
| --- | --- | --- |
| `people` | Roll number, name, status, PIN hash | Roll number is unique. **Names are not**; today's unique-name rule breaks with two students of the same name |
| `face_templates`, `person_photos` | Several faces and one photo per person | Kept inside the database, so they are deleted with the person |
| `meal_times` | Meal, start, end, valid from | Meals cannot overlap |
| `meal_records` | Person, date, meal, method, staff, time | **One counted meal per person, date and meal, enforced by the database** |
| `meal_corrections` | Record, change, reason, admin | Only added to |
| `rebates` | Person, first day, last day, reason, admin | No overlaps |
| `fee_rates` | Rate, valid from | Only added to |
| `attempts` | Time, reason, photo path | Cleared after 30 days |
| `users`, `audit_log` | Accounts, and who did what | Passwords hashed |

Coupon meals go in `meal_records` with their own type, outside the one-per-meal rule.
Old access logs stay readable. Existing data is backed up before it is converted.

### New code

| File | Job |
| --- | --- |
| `src/people.py` | People, templates, import, closing accounts |
| `src/meals.py` | The rule table in section 1, as one function with no camera or web code |
| `src/visits.py` | Turns many frames into one arrival; picks the nearest face |
| `src/rebates.py`, `src/fees.py` | Rebates and fee calculation |
| `src/reports.py` | Excel files and zips |
| `src/auth.py` | Logins, roles, PIN checks |
| `src/routes/` | Door, staff and admin pages, split out of `src/app.py` |

### Security

- Admin and staff roles, checked on the server for every request.
- The door screen has its own limited access and cannot list people or history.
- Listens only on the station by default. Laptop access over the network needs HTTPS.
- Form protection against cross-site requests, login limits, and an audit entry for every
  approval, correction, rebate, export and deletion.
- Before a real lock: add protection against photos, a safe release and a manual exit.

### Reliability

- A failed camera read retries, waiting longer each time. Meanwhile nobody is
  admitted by face, but PIN and staff approval keep working.
- Daily backup using SQLite's own backup, kept on another device. Copying `faces.db` alone
  can lose recent records.
- The Pi's clock must be right, or meals land in the wrong slot. Fit the Pi 5 clock battery
  and show a warning if the time looks wrong.
- If the station is down, staff keep a paper list and an admin enters it as staff records.

## 5. Build order

Each phase ends with all tests passing. Nothing launches until every phase is done.
Work order for now: 1, 3, 4, 5 without fee amounts, then 6. Phase 2 fits in when approved.

### Phase 1: Fix what is broken
- [x] CSV name can no longer write outside `reports/`; exports are not left on disk
- [x] Spreadsheet formulas in names are neutralised
- [x] Limits on `hours` and `limit`
- [x] Camera retries after a failed read
- [x] Clean shutdown, closed sessions and a working log file
- [x] Deleting a person removes every copy, including `encodings.pkl`, which is retired
- [x] Pin library versions; run the speech test on GitHub; correct old cooldown docs

*Done when:* each bug has a test that failed before the fix.

### Phase 2: Measure accuracy (on hold)
Phases 3 to 6 do not wait for this. Both station modes are built, so the result only
decides which one to use.

- [ ] Owner approves the dataset download
- [ ] Test 50, 200 and 1,000 people: wrong person, unknown accepted, not recognised
- [ ] Compare one capture with several

*Done when:* a report recommends face only, or roll number plus face.

### Growing from a small group to 1,000
- Every phase from 3 onwards is also tested with 1,000 made-up people and a semester of
  meals: search, check-in, reports and zips. This proves speed and capacity, **not
  recognition accuracy**, because made-up faces are not real ones.
- Lists are searched and loaded in pages, never all at once.
- The small group is real evidence too: record wrong and missed matches from day one.
- Accuracy for a small group says little about 1,000. Measure again before each large
  increase. Until it passes for that size, use roll number plus face.
- No fees are charged from face matches until accuracy passes.

### Phase 3: People and logins
- [x] New tables, with backup and conversion of existing data
- [x] Admin and staff accounts
- [x] Import names and roll numbers from a spreadsheet, with a preview of errors
- [x] Live capture of several photos, photo upload as backup, duplicate-face warning
- [x] PINs

*Done when:* two people with the same name work, and staff cannot open admin pages.

### Phase 4: Meals, coupons and rebates
- [x] One arrival per person, nearest face, simulated door
- [x] Every row of the rule table, for face, PIN and staff
- [x] Coupons, rebates and corrections
- [x] Attempt photos, meal photos and automatic clearing

*Done when:* every row has a test, including exact start and end times, and two check-ins at
the same instant count one meal.

### Phase 5: Files and fees
- [x] Excel file per person, and a monthly zip
- [x] Fee rates with start dates, and the old and new rule compared
- [x] Semester close

*Done when:* totals match a month worked out by hand. Fee amounts wait for the real rates.

### Phase 6: Screens
- [x] Mock-ups approved by the owner before coding
- [x] Door, then staff, then admin
- [x] Every state in section 3, keyboard use, contrast, long names

*Done when:* screenshots of every state are checked at touchscreen and laptop sizes.

### Phase 7: Laptop trial, then Pi
- [ ] Laptop webcam as the camera, with `/door` in one window and `/staff` in another
- [ ] A simulated meal rush using recorded frames
- [ ] A checklist for the owner's own Pi test, with space to note bugs
- [ ] Owner tests on the Pi later and reports bugs; fix and repeat
- [ ] Trial at one real meal beside the current process, comparing both counts

*Done when:* the trial counts agree and every serious bug is fixed. **Until the Pi test,
speed, camera, touchscreen and sound on the Pi are unproven.**

## 6. Needed from the owner (later)

The owner will provide these when ready. Do not start them before then.

| Needed | For | Blocks |
| --- | --- | --- |
| Approval to download a public face dataset | Accuracy test | Phase 2, and face only for a large group |
| Old fee rule and new meal rates | Fee amounts | Part of phase 5 |
| Official rebate rules: notice, shortest and longest stay | Rebate limits | Nothing; open dates until then |
| Mess closed days and holidays | Showing "Closed" in files | Nothing |
| Who will be the first admin | First account | Launch |
| Written approval covering fees and attempt photos | Real students' data | Launch |
| A Raspberry Pi with camera and touchscreen | Final test | Launch |

## 7. Not included

Student logins, more than one station, online payment, guest meals, and automatic detection
of photo tricks. The last is required before a real lock is connected.

# Running the mess station

[Back to the project](../README.md)

## Set up

1. Create an admin ([logins](accounts.md)) and add people ([people, faces and PINs](enrollment.md)).
2. On **Settings**, check the meal times. The start time counts, the end time does not.
3. Open **Settings** in the door touchscreen's browser and press **Use this browser as the
   door screen**. It stays signed in for 200 days and can open nothing else. Resetting that
   admin's password or disabling the account ends it.
4. Touch **Start door screen** once, so the browser may speak names.
5. Set `BACKUP_DIR` to a folder on another device for a daily copy. The newest 14 are kept.

## At the door

| Situation | Door | Recorded |
| --- | --- | --- |
| First time this meal | Opens | Meal and attendance |
| Already eaten | Opens | Repeat visit only |
| Guest with a paper coupon | Opens after staff press **Guest with coupon** | Guest meal, not linked to anyone |
| Snacks, to anyone | Opens, also on rebate or not enrolled | Free snack visit; enrolled people count once a day |
| Mess closed (outside meal times) | Closed. Face, PIN and staff approval are all refused | Nothing, not even failed attempts |
| On rebate, or account closed | Closed | Failed attempt |
| Not recognised for 3 seconds | Closed | One failed attempt with a photo |
| The record cannot be saved | Closed | Log file |

Face, PIN and staff approval follow the same rules. Only the nearest face is checked. If two
faces are about equally near, the screen asks for one person at a time. The same person counts
as arriving again only after 3 seconds out of view.

**The door is simulated until a lock is connected**, and the screens say so. See
[decision safety](decision-safety.md) before connecting one.

**Roll number plus face** in Settings makes people type their roll number first. The camera then
compares them with that one person, which is safer for a large group.

## Staff page

Compare the face at the door with the enrolled photo. **Not this person** cancels the meal and
keeps the photo as a failed attempt. This matters: someone holding up a student's photo is
recognised as that student, and only staff can notice.

**Guest with coupon** is for people who are not enrolled. Take the paper coupon first: each press
counts one guest meal and opens the door, only during meal times. It cannot be undone. Guests are
counted under Today and per day on the Guests sheet of the summary, and never affect fees.

**Snacks** are free. During snacks the door opens for everyone, so nobody is saved as a failed
attempt. Someone the camera does not know waits about 3 seconds. Snacks never affect fees.

## Student coupons

A booklet is worth 500 rupees, and one coupon rupee is one rupee. On the **Staff** page find a
student and press **Coupons**:

- **Add booklet** after they pay. The station only records this; it does not take money.
- Press an item to pay for it. The balance cannot go below zero.
- **Undo** reverses an entry of the same day. The record of both stays.

Admins set items and prices under **Settings**, and take them off sale on days they are not
served. Prices of past purchases do not change. Coupons are prepaid, so they never change mess
fees. They have their own sheet in each Excel file. Closing a semester deletes the balances, so
settle what is left first: the summary shows **Coupons left**.

## Rebates, corrections and files

Open a person on the **People** page.

- A **rebate** blocks eating between two dates. It cannot cover a day with a recorded meal.
  **End now** lets them eat again from today; days already passed stay on rebate.
- A **correction** adds a missing meal or removes a wrong one, always with a reason. The
  original record is kept.
- **Download Excel file** shows every day of a month. **Reports** has a zip for everyone.
  Make it outside meal times: 1,000 people took 25 seconds on a laptop and slows recognition.

Editing a downloaded file changes nothing. People with meal or rebate records can be closed but
not deleted, because the fees depend on them.

## Fees

Enter rates under **Reports**. Without rates, files show meals and no amounts. Rates are only added, each with a start date,
so earlier months keep theirs. If a day has no rate, no fee is shown.

- **New rule:** meals eaten x their rate, plus the fixed charge for each month with at least one
  enrolled day.
- **Old rule**, only for comparison: the daily charge x days not on rebate.

These formulas are assumptions until the mess authority confirms them. **Do not charge anyone
from face matches until recognition accuracy has been measured.**

## Photos and clearing

Photos of counted meals are deleted after 7 days, and failed attempts after 30. Copies in
`BACKUP_DIR` still contain them until those copies are removed.

After 6 months the station reminds you to close the semester under **Reports**: export everything, open some of the
files, then type the confirmation and your password. This deletes all people, faces, photos,
meals and history. Accounts, meal times, rates and the list of admin actions stay. If anything
changed after the export, you must export again.

## When something fails

- **Camera button:** **Turn camera off** in the menu releases the camera until somebody turns it on
  or the station restarts. PIN and staff approval keep working during meals.
- **Camera lost:** PIN and staff approval keep working. The camera is tried again by itself.
- **Station off:** keep a paper list. An admin adds the meals later as corrections.
- **Wrong clock:** meals would land on the wrong day. Staff and Settings show a warning if the
  clock is behind recorded meals. Fit the Raspberry Pi 5 clock battery.

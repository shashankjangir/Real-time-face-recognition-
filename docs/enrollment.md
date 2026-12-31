# People, faces and PINs

[Back to the project](../README.md)

Admins manage people on the **People** page. See [logins](accounts.md) to create an admin.

## Add people

- **One person:** press **Add person**, then enter a roll number and name.
- **A list:** press **Import list** and choose an Excel (.xlsx) or CSV file. The first row
  needs the headings `Roll number` and `Name`; `Entry number` also works. The preview shows
  new people, changed names and errors. Nothing is saved until you press **Import**, and
  then the whole list is saved or none of it.

Roll numbers are unique and saved in capitals without spaces. Names can repeat.

## Capture faces

Open a person and press **Capture face**. Save at least 3 and at most 5, for example with
and without glasses. Exactly one face may be visible, and quality must reach 0.70. **Upload
photo** is a backup and applies the same checks. The first saved face is also kept as a
small photo for staff to compare.

While you capture, face check-ins are paused and the door shows "Someone is being enrolled",
so nobody is counted for a meal by accident. PINs still work. Afterwards the person must step
away for 3 seconds before the camera checks them in.

The station asks before saving a face that looks like someone else, or that differs from
the person's earlier faces. If two people keep near-identical faces, neither may be
recognised. **Save anyway** stores exactly the capture you were asked about.

Recognition compares a person's closest face with the closest face of anyone else, so one
person's captures never compete with each other.

## PINs

The person types a 4-digit PIN on the People page. Very easy PINs are refused, and five wrong
tries lock it for 5 minutes. PINs are stored only in protected form.

## Close or delete

| | Close account | Delete person |
| --- | --- | --- |
| Faces, photo and PIN | Removed | Removed |
| Name and roll number | Kept | Removed |
| Access history | Kept | Kept with the name, without the roll number |

Deleted face data is overwritten in the database, its temporary files and the old
`encodings.pkl`. If the database is busy, the log warns that the last traces leave the
`-wal` file later. **Backups are not changed**, including the one made during an update.

## Command line

```bash
python enroll.py --roll 2021CS101 --name "Jane Doe" --image portrait.jpg
python enroll.py --delete 2021CS101
```

Restart a running station after adding a face this way. `--delete` also accepts a name if
only one person has it. `python enroll.py --synthetic 50` adds made-up people; use it only
with a test database.

## Updating from an older version

On its first start the station copies the old database to `data/backups/`, then converts it.
If anything fails, the old database stays as it was. People keep their history and face, but
have no roll number yet: on the People page choose **No roll number** and fill them in.
The backup contains face data. Delete it once everything looks right.

**From the dlib engine to SCRFD and ArcFace:** old faces cannot be used by the new model. On the
first start the station rebuilds one face per person from their enrolled photo. Anyone without
a usable photo appears under **No face yet** and must be captured again. Capture two or three
fresh faces for everyone, because one converted photo is weaker than several captures.

## Diagnose a low quality score

While you capture, the People page checks the current camera picture every 1.5 seconds
and shows its quality and one tip. It does not save anything. The score combines sharpness (40% weight), brightness (30%) and face size (30%), using the same
heuristic as enrollment. The threshold remains 0.70. The score is not recognition
accuracy and is not a calibrated probability.

For example, a well-lit face at least 100 pixels across scores only 0.60 if its
sharpness component is zero. Adding more light will not necessarily fix blur,
and direct phone flash can reduce the brightness component through overexposure.
Follow the tip to tell blur, lighting and a small face apart.
A quality check describes one frame; enrollment validates a fresh frame again.

Camera Module 3 now explicitly uses continuous autofocus when the camera exposes
`AfMode`. Settings, under Station health, shows whether this mode was enabled, not whether the
lens has actually achieved focus. Keep your face near the centre, hold still,
use steady diffuse light, clean the lens and avoid being too close. If sharpness
stays low, compare a native `rpicam-hello` preview on the Pi with the web preview
before changing thresholds. Continuous autofocus is documented in the
[official Picamera2 manual](https://datasheets.raspberrypi.com/camera/picamera2-manual.pdf).

Quality checks use `POST /api/enrollment/quality`. Missing/multiple faces are reported
without a readiness score; camera/model failures remain explicit errors.


### Unknown faces and identity assignment

A face matches when its cosine distance is at most 0.55 and the next closest person is at least
0.10 further away. Near-ties, damaged data and anything further away count as Unknown. These
are cautious starting values, not accuracy claims: check them with separate pictures of
enrolled and unenrolled people. Limits of other models, such as dlib's, cannot be reused.
If a person was enrolled with the wrong face, remove their faces and capture again; software cannot infer who
an incorrectly labelled stored face really belongs to. Historical logs are not
rewritten by this fix.

An ALLOW decision followed by `not_configured` means the application's
`ACCESS_ACTION` callback is absent. It is not confirmation of a physical unlock.
The screens show "Simulated door" while audit
codes remain unchanged.

Move the floating camera using its top header (mouse or touch). With that header
focused, arrow keys move it and Home returns it to the bottom center. Its position
is kept during scrolling within the page and clamped when resizing the window.


### Field testing: glasses, lighting, and lookalikes

Access is decided on the first recognised frame of each arrival, for the nearest person only.
There is no confirmation count. See [the mess station](mess.md) for queues and repeat visits.

Glasses: capture the person with and without them, in ordinary diffuse light and
without reflections over the eyes. More faces per person can also increase wrong
matches; this has not been measured yet. Do not loosen the threshold just to fix
glasses failures.

Lighting: supported Picamera2 auto exposure and auto white balance controls are
explicitly enabled. Use the quality check's brightness and sharpness values in
normal room lighting, then under steady frontal diffuse light. A phone flash can
create glasses reflections and does not test normal operating conditions. At a
fixed frame rate, exposure time is limited; brightening a dark noisy image in
software cannot restore missing facial detail. Check camera exposure/gain on the
Pi before changing the capture frame rate or tuning exposure compensation.

Lookalikes: the runner-up margin only compares enrolled identities. It cannot
reject an unseen lookalike merely because the real person is not enrolled.
Three consistent wrong matches are still wrong. Collect separate labelled known
and unknown captures, including the observed lookalike pairs, to select and
validate the threshold. Measure false acceptance and false rejection separately,
with glasses and lighting conditions recorded. If the two distance distributions
overlap, require another credential for access rather than claiming face-only
recognition can distinguish these people reliably.

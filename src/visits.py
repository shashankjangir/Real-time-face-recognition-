"""Turn a stream of camera frames into arrivals: one person walking up is one event."""
import cv2

from . import config


def area(face):
    return max(0, face.box.bottom - face.box.top) * max(0, face.box.right - face.box.left)


def nearest(faces):
    """Return the largest face, and whether another is nearly as large so the choice is unsafe."""
    ordered = sorted(faces, key=area, reverse=True)
    crowded = len(ordered) > 1 and area(ordered[1]) >= config.SAME_DISTANCE_RATIO * area(ordered[0])
    return (ordered[0] if ordered else None), crowded


def face_photo(frame, box, size):
    """A small JPEG of a face with some surroundings, or None."""
    margin = (box.bottom - box.top) // 2
    height, width = frame.shape[:2]
    crop = frame[max(0, box.top - margin):min(height, box.bottom + margin),
                 max(0, box.left - margin):min(width, box.right + margin)]
    if crop.size == 0:
        return None
    scale = min(1.0, size / max(crop.shape[:2]))
    ok, jpeg = cv2.imencode('.jpg', cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA),
                            [cv2.IMWRITE_JPEG_QUALITY, 85])
    return jpeg.tobytes() if ok else None


class Arrivals:
    """Remembers who is standing there. Times are seconds from any steady clock."""
    def __init__(self):
        self.last_seen = {}
        self.handled = set()
        self.unknown_since = self.unknown_last = None
        self.unknown_handled = False

    def update(self, faces, now, who):
        """who(face) gives a person ID or None. Returns (event, nearest face, person ID).

        event is 'arrival', 'unknown' (not recognised for a while), or a state without anything
        to record: 'empty', 'crowded', 'looking' (not recognised yet) or 'waiting' (already handled).
        """
        gap = config.ARRIVAL_GAP_SECONDS
        for person in [person for person, seen in self.last_seen.items() if now - seen > gap]:
            del self.last_seen[person]
            self.handled.discard(person)
        if self.unknown_last is not None and now - self.unknown_last > gap:
            self.unknown_since = self.unknown_last = None
            self.unknown_handled = False

        people = {id(face): who(face) for face in faces}
        for person in people.values():
            if person is not None:
                self.last_seen[person] = now
        face, crowded = nearest(faces)
        if face is None:
            return 'empty', None, None
        if crowded:
            return 'crowded', face, None
        person = people[id(face)]
        if person is not None:
            self.unknown_since = None
            if person in self.handled:
                return 'waiting', face, person
            self.handled.add(person)
            return 'arrival', face, person
        if self.unknown_since is None:
            self.unknown_since = now
        self.unknown_last = now
        if self.unknown_handled:
            return 'waiting', face, None
        if now - self.unknown_since >= config.UNKNOWN_SECONDS:
            self.unknown_handled = True
            return 'unknown', face, None
        return 'looking', face, None

    def ignore(self, people, anyone, now):
        """Treat everyone in view as handled, so they only count after leaving and coming back."""
        for person in people:
            self.last_seen[person] = now
            self.handled.add(person)
        if anyone:
            self.unknown_since = self.unknown_since or now
            self.unknown_last, self.unknown_handled = now, True

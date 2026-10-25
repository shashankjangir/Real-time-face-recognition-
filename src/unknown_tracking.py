"""Bounded temporal evidence collection with asynchronous persistent face memory."""
from dataclasses import dataclass, field
import logging
from queue import Queue, Empty, Full
import threading
import time
import uuid
import cv2
import numpy as np
from . import config
from .unknowns import distance, vector, label, get_unknown_store

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class Track:
    anchor: np.ndarray
    seen: float
    token: str = field(default_factory=lambda: uuid.uuid4().hex)
    person_id: int = None
    identity_id: int = None
    sampled: float = -float('inf')
    saved: float = -float('inf')
    samples: list = field(default_factory=list)


def crop_observation(frame, face):
    from .enroll import face_quality_report
    score = face_quality_report(frame, face.box)['score']
    if score < config.UNKNOWN_MIN_QUALITY:
        return None
    b = face.box
    h, w = frame.shape[:2]
    crop = frame[max(0,b.top):min(h,b.bottom),max(0,b.left):min(w,b.right)]
    if not crop.size:
        return None
    pose = None
    points = getattr(face, 'landmarks', None)
    confidence = getattr(face, 'detection_confidence', None)
    if confidence is not None and confidence < .7:
        return None
    if points is not None:
        points = np.asarray(points, dtype=np.float32)
        if points.shape == (5,2) and np.isfinite(points).all():
            eyes = points[1]-points[0]
            separation = float(np.linalg.norm(eyes))
            if separation > 1:
                pose = float(np.dot(points[2]-(points[0]+points[1])/2, eyes/separation) / separation)
                if abs(pose) > .65:
                    return None
                target = np.array([[38.3,51.7],[73.5,51.5],[56,71.7],[41.5,92.4],[70.7,92.2]], np.float32)
                matrix, _ = cv2.estimateAffinePartial2D(points, target, method=cv2.LMEDS)
                if matrix is not None:
                    crop = cv2.warpAffine(frame, matrix, (112,112))
    if max(crop.shape[:2]) > 240:
        scale = 240/max(crop.shape[:2])
        crop = cv2.resize(crop, None, fx=scale, fy=scale)
    return dict(encoding=vector(face.encoding), quality=score, crop=crop.copy(), pose=pose)


class UnknownMemory:
    def __init__(self, db):
        self.store = get_unknown_store(db)
        self.lock = threading.Lock()
        self.tracks = []
        self.queue = Queue(maxsize=2)
        self.stop_event = threading.Event()
        self.error = None
        self.known_links = {}
        self.dropped = 0
        self.thread = threading.Thread(target=self._run, name='UnknownMemory', daemon=True)

    def start(self):
        self.thread.start()

    def observe(self, frame, faces, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            self.tracks = [t for t in self.tracks if now-t.seen <= config.UNKNOWN_TRACK_GAP_SECONDS and t.person_id not in self.store.retired_ids]
            available = list(self.tracks)
            batch = []
            active = []
            for face in faces:
                embedding = vector(face.encoding)
                ranked = sorted((distance(embedding,t.anchor), i, t) for i,t in enumerate(available))
                track = None
                if ranked and ranked[0][0] <= config.UNKNOWN_MATCH_THRESHOLD:
                    if len(ranked) == 1 or ranked[1][0]-ranked[0][0] >= config.UNKNOWN_MIN_MARGIN:
                        track = ranked[0][2]
                        available.remove(track)
                if track is None:
                    track = Track(embedding, now)
                    self.tracks.append(track)
                track.seen = now
                active.append(track)
                if face.is_match and face.identity_id is not None:
                    track.identity_id = face.identity_id
                    links = self.known_links.get(face.identity_id, ())
                    if links:
                        face.unknown_id = label(links[0])
                else:
                    track.identity_id = None
                    # A track never promotes an unverified observation to access-authorized.
                    if track.person_id is not None:
                        face.unknown_id = label(track.person_id)
                        face.name = face.unknown_id
                    if now-track.sampled >= config.UNKNOWN_SAMPLE_INTERVAL_SECONDS:
                        track.sampled = now
                        sample = crop_observation(frame, face)
                        if sample:
                            track.samples.append(sample)
                            track.samples = sorted(track.samples, key=lambda s:s['quality'], reverse=True)[:config.UNKNOWN_MAX_SAMPLES]
                if now-track.saved >= config.UNKNOWN_SAVE_INTERVAL_SECONDS and (track.identity_id or len(track.samples) >= config.UNKNOWN_MIN_OBSERVATIONS):
                    batch.append((track, list(track.samples), track.identity_id))
            if batch:
                try:
                    self.queue.put_nowait((batch, active))
                    for t, _, _ in batch:
                        t.saved = now
                except Full:
                    self.dropped += 1

    def _run(self):
        next_cleanup = 0
        while not self.stop_event.is_set() or not self.queue.empty():
            try:
                if time.monotonic() >= next_cleanup:
                    next_cleanup = time.monotonic()+60
                    self.store.expire()
                    self.store.export_csv()
                try:
                    batch, active = self.queue.get(timeout=.2)
                except Empty:
                    continue
                try:
                    links = {}
                    with self.store.lock, self.store.db.pool.get_connection() as conn:
                        for r in conn.execute('SELECT id,identity_id FROM unknown_people WHERE identity_id IS NOT NULL AND status<>"Deleted"'):
                            links.setdefault(r['identity_id'], []).append(r['id'])
                    with self.lock:
                        self.known_links = links
                    for track, samples, known_id in batch:
                        if known_id:
                            self.store.touch_known(known_id, track.token)
                            continue
                        with self.lock:
                            excluded = {t.person_id for t in active if t is not track and t.person_id is not None}
                            for other in active:
                                if other is not track and other.identity_id:
                                    excluded.update(self.known_links.get(other.identity_id, ()))
                            person_id = track.person_id
                        resolved = self.store.resolve(samples, track.token, excluded, person_id)
                        if resolved is not None:
                            with self.lock:
                                track.person_id = resolved
                    self.store.export_csv()
                    self.error = self.store.error
                finally:
                    self.queue.task_done()
            except Exception as exc:
                self.error = str(exc)
                logger.exception('Unknown identity memory failed; camera continues')
                self.stop_event.wait(.5)

    def stop(self):
        self.stop_event.set()
        if self.thread.ident is not None:
            self.thread.join(timeout=10)
            if self.thread.is_alive():
                raise RuntimeError('Unknown identity storage did not stop.')

    def snapshot(self):
        return dict(enabled=config.UNKNOWN_CAPTURE_ENABLED, queued=self.queue.qsize(), dropped=self.dropped,
                    error=self.error or self.store.error, retention_days=config.UNKNOWN_RETENTION_DAYS)

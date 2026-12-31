"""
Face Enrollment Module for Real-Time Facial Recognition & Access System
Extracts face data with image quality validation and SQLite persistence.
"""

import os
import logging
import numpy as np
import cv2

from . import config
from .database import get_db_manager, DatabaseManager
from .people import PersonError
from .recognition_engine import RecognitionEngine, normalize_vector
from .visits import face_photo

logger = logging.getLogger(__name__)


def face_quality_report(frame_bgr, box):
    """Explain the enrollment heuristic; not a calibrated recognition probability."""
    h, w = frame_bgr.shape[:2]
    t, r, b, l = max(0, box.top), min(w, box.right), min(h, box.bottom), max(0, box.left)
    if b <= t or r <= l:
        return dict(score=0.0, threshold=config.ENROLLMENT_MIN_QUALITY, ready=False,
                    components={}, guidance=['Face crop is outside the image.'])
    gray = cv2.cvtColor(frame_bgr[t:b, l:r], cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(np.mean(gray))
    sharpness_score = min(1.0, sharpness / 300.0)
    brightness_score = (1.0 if 70 <= brightness <= 190 else
                        max(0.2, 1.0-min(abs(brightness-70), abs(brightness-190))/70.0))
    size = min(r-l, b-t)
    size_score = min(1.0, size/100.0)
    score = round(.4*sharpness_score + .3*brightness_score + .3*size_score, 3)
    guidance = []
    if sharpness_score < .75:
        guidance.append('Sharpness is low. Hold still, keep your face near the centre, and give autofocus time to settle. Check the lens is clean.')
    if brightness < 70:
        guidance.append('Face is too dark. Use a steady, diffuse light in front of you.')
    elif brightness > 190:
        guidance.append('Face is too bright. Move direct light away; avoid pointing a phone flash at your face.')
    if size < 100:
        guidance.append('Face is small in the image. Move closer gradually while staying within focus range.')
    if not guidance:
        guidance.append('Capture conditions look suitable. Enrollment will check a fresh frame.')
    return dict(score=score, threshold=config.ENROLLMENT_MIN_QUALITY,
                ready=score >= config.ENROLLMENT_MIN_QUALITY,
                components=dict(sharpness=dict(score=round(sharpness_score,3), value=round(sharpness,1), unit='Laplacian variance', weight=.4),
                                brightness=dict(score=round(brightness_score,3), value=round(brightness,1), unit='mean / 255', weight=.3),
                                size=dict(score=round(size_score,3), value=size, unit='px, shortest side', weight=.3)),
                face_width=r-l, face_height=b-t, guidance=guidance)


def assess_face_quality(frame_bgr, box):
    return face_quality_report(frame_bgr, box)['score']


def _check_frame(frame_bgr, engine):
    if frame_bgr is None or not isinstance(frame_bgr, np.ndarray) or frame_bgr.size == 0:
        raise ValueError("No camera frame is available. Please capture again.")
    detections = engine.detect_and_extract(frame_bgr, strict=True)
    if len(detections) != 1:
        raise ValueError("Exactly one face is required for enrollment.")
    box, embedding = detections[0]
    if embedding.shape != (config.EMBEDDING_SIZE,) or not np.isfinite(embedding).all() or np.linalg.norm(embedding) < 1e-10:
        raise ValueError("Invalid face embedding. Please capture again.")
    quality = assess_face_quality(frame_bgr, box)
    if quality < config.ENROLLMENT_MIN_QUALITY:
        raise ValueError(
            f"Face quality {quality:.3f} is below the required {config.ENROLLMENT_MIN_QUALITY:.3f}. "
            "Improve lighting, focus, and face size, then capture again."
        )
    return box, embedding, quality


def validate_enrollment_frame(frame_bgr, engine):
    """Require one real detected face, a valid embedding, and measured quality."""
    _, embedding, quality = _check_frame(frame_bgr, engine)
    return embedding, quality


def capture_face(frame_bgr, engine):
    """Validate a frame and return its embedding, quality and a small JPEG of the face."""
    box, embedding, quality = _check_frame(frame_bgr, engine)
    photo = face_photo(frame_bgr, box, 320)
    if photo is None:
        raise RuntimeError("The face photo could not be saved.")
    return embedding, quality, photo


def convert_old_faces(db, engine):
    """Rebuild faces saved with another model from each person's enrolled photo.

    Returns (converted, names of people who must be captured again).
    """
    converted, missing = 0, []
    for person_id in db.people.old_faces():
        jpeg, embedding = db.people.photo(person_id), None
        if jpeg:
            picture = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
            faces = engine.detect_and_extract(picture) if picture is not None else []
            if len(faces) == 1:
                embedding = faces[0][1]
        db.people.replace_old_faces(person_id, embedding)
        if embedding is not None:
            converted += 1
        else:
            missing.append(db.people.get(person_id)['name'])
    if converted or missing:
        db.purge_deleted_data()
    return converted, missing


def enroll_from_image_file(image_path: str, name: str, roll_number: str, db_manager: DatabaseManager = None,
                           accept_warnings: bool = False) -> bool:
    """Add one face from an image file, creating the person if the roll number is new."""
    if not os.path.exists(image_path):
        print(f"File not found: {image_path}")
        return False
    frame_bgr = cv2.imread(image_path)
    if frame_bgr is None:
        print(f"Could not read image: {image_path}")
        return False

    db = db_manager or get_db_manager()
    try:
        embedding, quality, photo = capture_face(frame_bgr, RecognitionEngine(db_manager=db))
        person = db.people.by_roll(roll_number)
        if person and person['name'] != name:
            raise PersonError(f"Roll number {person['roll_number']} belongs to {person['name']}.")
        warnings = db.people.face_warnings(person['id'] if person else None, embedding)
        if warnings and not accept_warnings:
            raise PersonError(' '.join(message for message, _ in warnings) + ' Nothing was saved. Add --yes to save it anyway.')
        person_id = person['id'] if person else db.people.add(name, roll_number)
        count = db.people.add_face(person_id, embedding, quality, 'photo', photo)
    except (ValueError, RuntimeError) as exc:
        print(str(exc))
        return False
    print(f"Saved face {count} of {name} (quality {quality:.2f}).")
    return True


def enroll_synthetic_people(count: int, db_manager: DatabaseManager = None, faces: int = 1) -> int:
    """Add made-up people with random face data, to test speed and size. Never use on real data."""
    db = db_manager or get_db_manager()
    rng = np.random.RandomState(1337)
    for number in range(1, count + 1):
        person_id = db.people.add(f"Test Person {number}", f"TEST-{number:04d}")
        base = normalize_vector(rng.randn(config.EMBEDDING_SIZE))
        for _ in range(faces):
            db.people.add_face(person_id, base + rng.randn(config.EMBEDDING_SIZE) * 0.01, 0.9, 'synthetic')
    return count

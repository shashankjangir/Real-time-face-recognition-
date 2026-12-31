"""The dlib engine this project used until 31 December 2026. Nothing in the station uses it.

It finds faces with dlib's HOG detector and describes each with 128 numbers from dlib's ResNet.
Faces saved with it cannot be compared with SCRFD and ArcFace faces.
"""
import threading
from typing import List, Tuple

import dlib
import face_recognition
import numpy as np

_thread = threading.local()
_model_lock = threading.Lock()


def find_faces(rgb) -> List[Tuple[int, int, int, int]]:
    """Return (top, right, bottom, left) of each face.

    face_recognition.face_locations shares one detector between threads. The detector keeps
    working data inside itself, so simultaneous calls return wrong boxes. Each thread needs its own.
    """
    if not hasattr(_thread, 'detector'):
        _thread.detector = dlib.get_frontal_face_detector()
    height, width = rgb.shape[:2]
    return [(max(box.top(), 0), min(box.right(), width), min(box.bottom(), height), max(box.left(), 0))
            for box in _thread.detector(rgb, 1)]


def encode_faces(rgb, locations):
    """Return a 128-number unit vector for each location."""
    with _model_lock:
        encodings = face_recognition.face_encodings(rgb, locations, num_jitters=1)
    return [np.asarray(encoding, dtype=np.float32) / np.linalg.norm(encoding) for encoding in encodings]

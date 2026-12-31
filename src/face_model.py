"""Finds faces with SCRFD and turns each into 512 numbers with ArcFace, using ONNX Runtime.

Both models come from InsightFace's buffalo_sc pack; scripts/get_models.py fetches them. They are
offered for non-commercial research only. Everything runs on this computer.
"""
import hashlib
import threading
from dataclasses import dataclass

import cv2
import numpy as np

from . import config

try:
    import onnxruntime
except ImportError:
    onnxruntime = None

DETECTOR = ('det_500m.onnx', '5e4447f50245bbd7966bd6c0fa52938c61474a04ec7def48753668a9d8b4ea3a')
RECOGNISER = ('w600k_mbf.onnx', '9cc6e4a75f0e2bf0b1aed94578f144d15175f357bdc05e815e5c4a02b319eb4f')
STRIDES = (8, 16, 32)
ANCHORS = 2  # Per position

# Where ArcFace expects the eyes, nose and mouth corners in its 112 x 112 picture.
FACE_TEMPLATE = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
                          [41.5493, 92.3655], [70.7299, 92.2041]], dtype=np.float32)

_lock = threading.Lock()
_sessions = None


@dataclass
class Detection:
    box: tuple  # (top, right, bottom, left), whole pixels inside the picture
    landmarks: np.ndarray  # Five (x, y) points
    score: float


def problem():
    """Why the model cannot run, or None. Quick enough to ask often."""
    if onnxruntime is None:
        return 'Recognition needs ONNX Runtime. Run: python -m pip install -r requirements.txt'
    if any(not (config.MODELS_DIR / name).is_file() for name, _ in (DETECTOR, RECOGNISER)):
        return 'The face models are missing. Run: python scripts/get_models.py'
    return None


def _load():
    global _sessions
    with _lock:
        if _sessions is None:
            if problem():
                raise RuntimeError(problem())
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = config.MODEL_THREADS  # Several frames already run side by side.
            loaded = []
            for name, expected in (DETECTOR, RECOGNISER):
                data = (config.MODELS_DIR / name).read_bytes()
                if hashlib.sha256(data).hexdigest() != expected:
                    raise RuntimeError(f'The model file {name} is damaged. Run: python scripts/get_models.py')
                loaded.append(onnxruntime.InferenceSession(data, options, providers=['CPUExecutionProvider']))
            _sessions = tuple(loaded)
        return _sessions


def find_faces(frame_bgr):
    """Return a Detection for each face, most certain first."""
    detector, _ = _load()
    height, width = frame_bgr.shape[:2]
    scale = min(1.0, config.DETECTION_SIZE / max(height, width))
    small = cv2.resize(frame_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame_bgr
    # The model was made for a square picture, so the rest is filled with black.
    side = config.DETECTION_SIZE
    padded = np.zeros((side, side, 3), dtype=np.uint8)
    padded[:small.shape[0], :small.shape[1]] = small
    blob = cv2.dnn.blobFromImage(padded, 1 / 128, (side, side), (127.5, 127.5, 127.5), swapRB=True)
    outputs = detector.run(None, {detector.get_inputs()[0].name: blob})

    boxes, points, scores = [], [], []
    for level, stride in enumerate(STRIDES):
        score = outputs[level][:, 0]
        keep = np.flatnonzero(score >= config.DETECTION_SCORE)
        if not len(keep):
            continue
        # Each output row belongs to one of two anchors at a grid position.
        place = keep // ANCHORS
        across = side // stride
        centres = np.stack([place % across, place // across], axis=1).astype(np.float32) * stride
        sides = outputs[level + 3][keep] * stride
        boxes.append(np.concatenate([centres - sides[:, :2], centres + sides[:, 2:]], axis=1))
        points.append(outputs[level + 6][keep].reshape(-1, 5, 2) * stride + centres[:, None])
        scores.append(score[keep])
    if not boxes:
        return []
    boxes, points, scores = np.concatenate(boxes) / scale, np.concatenate(points) / scale, np.concatenate(scores)

    found = []
    for number in _without_overlaps(boxes, scores):
        left, top, right, bottom = boxes[number]
        box = (max(0, int(round(top))), min(width, int(round(right))), min(height, int(round(bottom))), max(0, int(round(left))))
        if min(box[1] - box[3], box[2] - box[0]) >= config.MIN_FACE_SIZE:
            found.append(Detection(box, points[number], float(scores[number])))
    return found


def _without_overlaps(boxes, scores, limit=0.4):
    """Keep the most certain of boxes that cover the same face."""
    order, kept = np.argsort(-scores), []
    areas = np.prod(boxes[:, 2:] - boxes[:, :2], axis=1)
    while len(order):
        best, rest = order[0], order[1:]
        kept.append(best)
        overlap = np.clip(np.minimum(boxes[best, 2:], boxes[rest, 2:]) - np.maximum(boxes[best, :2], boxes[rest, :2]), 0, None).prod(axis=1)
        order = rest[overlap / (areas[best] + areas[rest] - overlap) <= limit]
    return kept


def alignment(landmarks):
    """The turn, size and shift that best move the landmarks onto the template (Umeyama's method)."""
    source, target = np.asarray(landmarks, dtype=np.float64), FACE_TEMPLATE.astype(np.float64)
    source_mean, target_mean = source.mean(axis=0), target.mean(axis=0)
    source, target = source - source_mean, target - target_mean
    u, spread, vt = np.linalg.svd(target.T @ source / len(source))
    signs = np.array([1.0, np.sign(np.linalg.det(u) * np.linalg.det(vt)) or 1.0])
    turn = u @ np.diag(signs) @ vt
    variance = source.var(axis=0).sum()
    if variance < 1e-6:
        raise RuntimeError('Face landmarks could not be used')
    size = (spread * signs).sum() / variance
    return np.column_stack([size * turn, target_mean - size * turn @ source_mean])


def encode(frame_bgr, landmarks):
    """Return the 512 numbers that describe one face, as a vector of length 1."""
    _, recogniser = _load()
    face = cv2.warpAffine(frame_bgr, alignment(landmarks), (112, 112), borderValue=0)
    blob = cv2.dnn.blobFromImage(face, 1 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True)
    vector = recogniser.run(None, {recogniser.get_inputs()[0].name: blob})[0][0].astype(np.float32)
    length = np.linalg.norm(vector)
    if vector.shape != (config.EMBEDDING_SIZE,) or not np.isfinite(vector).all() or length < 1e-10:
        raise RuntimeError('Invalid face embedding')
    return vector / length

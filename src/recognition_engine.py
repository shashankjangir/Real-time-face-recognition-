"""
Recognition Engine Module for Real-Time Facial Recognition & Access System
SCRFD and ArcFace face data (512 numbers per face), vectorized cosine-distance matching,
producer-consumer worker threads, and real-time video annotation overlay.
"""

import threading
import time
import logging
from typing import List, Dict, Tuple, Optional, Any
from dataclasses import dataclass
from queue import Queue, Empty
import numpy as np
import cv2

from . import config, face_model
from .database import get_db_manager, DatabaseManager

logger = logging.getLogger(__name__)


@dataclass
class FaceBox:
    """Bounding box: (top, right, bottom, left) in whole pixels."""
    top: int
    right: int
    bottom: int
    left: int

    @property
    def cv2_rect(self) -> Tuple[int, int, int, int]:
        """Convert to OpenCV format: (x, y, w, h)."""
        return self.left, self.top, self.right - self.left, self.bottom - self.top


@dataclass
class RecognizedFace:
    """Detection and matching result for a single face."""
    box: FaceBox
    encoding: np.ndarray  # 512 numbers, length 1
    name: str
    confidence: float
    match_distance: float
    is_match: bool
    identity_id: Optional[int] = None
    inference_time_ms: float = 0.0
    decision: str = "deny"
    reason: str = "not_evaluated"
    action_outcome: str = "not_requested"


# ============================================================================
# VECTORIZED COSINE DISTANCE MATCHING
# ============================================================================

def normalize_vector(v: np.ndarray) -> np.ndarray:
    """Project vector onto unit hypersphere (L2-norm = 1.0)."""
    norm = np.linalg.norm(v)
    if norm < 1e-10:
        return v
    return v / norm


def compute_cosine_distance(vec1: np.ndarray, vec2: np.ndarray) -> float:
    """
    Cosine distance between two embeddings: 1.0 - (u . v) / (||u|| * ||v||).
    Range: 0.0 (identical) to 2.0 (opposite).
    """
    u = normalize_vector(vec1)
    v = normalize_vector(vec2)
    similarity = float(np.dot(u, v))
    return max(0.0, 1.0 - similarity)


def batch_cosine_distances(known_matrix: np.ndarray, query_vec: np.ndarray) -> np.ndarray:
    """
    Vectorized cosine distance matching across N enrolled identities.
    Uses NumPy matrix-vector multiplication.
    """
    if len(known_matrix) == 0:
        return np.array([], dtype=np.float32)

    # Normalize query
    q_norm = normalize_vector(query_vec)

    # Normalize rows of known matrix
    norms = np.linalg.norm(known_matrix, axis=1, keepdims=True)
    norms[norms < 1e-10] = 1.0
    known_norm = known_matrix / norms

    # Dot product similarity
    similarities = np.dot(known_norm, q_norm)
    similarities = np.clip(similarities, -1.0, 1.0)
    return 1.0 - similarities


class AnnotationOverlay:
    """
    Thread-safe visual overlay manager.
    Caches latest detected face boxes and recognition labels to render onto live video stream.
    """
    def __init__(self):
        self.faces: List[RecognizedFace] = []
        self.timestamp = 0.0
        self.frame_id = -1
        self.lock = threading.Lock()
        self.fps: float = 0.0
        self.latency_ms: float = 0.0

    def update(self, faces: List[RecognizedFace], latency_ms: float = 0.0, fps: float = 0.0, frame_id=None):
        with self.lock:
            if frame_id is not None:
                if frame_id < self.frame_id:
                    return
                self.frame_id = frame_id
            self.faces = faces
            self.timestamp = time.time()
            self.latency_ms = latency_ms
            if fps > 0:
                self.fps = fps

    def get_active_faces(self, max_age_seconds: float = 0.8) -> List[RecognizedFace]:
        with self.lock:
            if time.time() - self.timestamp > max_age_seconds:
                return []
            return list(self.faces)

    def render(self, frame: np.ndarray) -> np.ndarray:
        """Draw bounding boxes, and names onto the frame."""
        vis = frame.copy()
        faces = self.get_active_faces()

        for face in faces:
            decided = face.decision in ('allow', 'deny')
            green = face.decision == 'allow'
            color = config.COLOR_KNOWN_FACE if green else config.COLOR_UNKNOWN_FACE if decided else config.COLOR_OTHER_FACE
            b = face.box

            # Draw outer rectangle
            cv2.rectangle(vis, (b.left, b.top), (b.right, b.bottom), color, config.COLOR_BOX_THICKNESS)

            if not decided:
                continue  # Only the nearest person is checked.
            label = f"{face.name}: {'ALLOWED' if green else 'DENIED'}"
            font = cv2.FONT_HERSHEY_SIMPLEX
            scale = config.TEXT_FONT_SCALE
            thickness = config.TEXT_THICKNESS

            (tw, th), baseline = cv2.getTextSize(label, font, scale, thickness)
            label_top = max(0, b.top - th - 10)
            cv2.rectangle(vis, (b.left, label_top), (b.left + tw + 12, label_top + th + 8), color, -1)
            cv2.putText(vis, label, (b.left + 6, label_top + th + 4), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)

        return vis


# ============================================================================
# CORE RECOGNITION ENGINE
# ============================================================================

class RecognitionEngine:
    """
    Optimized facial recognition engine supporting:
    - Pretrained SCRFD detection and ArcFace embeddings
    - Vectorized cosine-distance matrix matching
    - Accuracy and latency require real evaluation
    """

    def __init__(self, db_manager: DatabaseManager = None):
        self.db_manager = db_manager or get_db_manager()
        self.overlay = AnnotationOverlay()
        self.threshold = config.RECOGNITION_THRESHOLD
        self.decision_coordinator = None

        # One entry per person. A person's faces sit together in the matrix, from their start row.
        self.known_names: List[str] = []
        self.known_ids: List[int] = []
        self.known_starts: List[int] = []
        self.known_matrix: np.ndarray = np.empty((0, config.EMBEDDING_SIZE), dtype=np.float32)

        self.lock = threading.Lock()
        self.reload_identities()

    def reload_identities(self):
        """Load every face of every active person into one matrix."""
        with self.lock:
            names, ids, starts, vectors = [], [], [], []
            for row in self.db_manager.people.templates():
                vector = np.frombuffer(row['encoding'], dtype=np.float64) if len(row['encoding']) == config.EMBEDDING_SIZE * 8 else np.empty(0)
                if len(vector) != config.EMBEDDING_SIZE or not np.isfinite(vector).all() or np.linalg.norm(vector) <= 1e-10:
                    logger.warning("Ignored damaged face data of person %s", row['person_id'])
                    continue
                if not ids or ids[-1] != row['person_id']:
                    ids.append(row['person_id'])
                    names.append(row['name'])
                    starts.append(len(vectors))
                vectors.append(normalize_vector(vector.astype(np.float32)))
            self.known_names, self.known_ids, self.known_starts = names, ids, starts
            self.known_matrix = np.array(vectors, dtype=np.float32) if vectors else np.empty((0, config.EMBEDDING_SIZE), dtype=np.float32)
            logger.info("Loaded %d faces of %d people.", len(vectors), len(ids))

    @staticmethod
    def ensure_model_available():
        if face_model.problem():
            raise RuntimeError(face_model.problem())

    def detect_and_extract(self, frame_bgr, strict=False):
        """Return (box, 512 numbers) for each face. strict allows exactly one face."""
        self.ensure_model_available()
        try:
            found = face_model.find_faces(frame_bgr)
        except Exception as exc:
            raise RuntimeError("Face detection failed") from exc
        if strict and len(found) != 1:
            raise ValueError("Exactly one face is required for enrollment; found %d." % len(found))
        try:
            return [(FaceBox(*face.box), face_model.encode(frame_bgr, face.landmarks)) for face in found]
        except Exception as exc:
            raise RuntimeError("Face extraction failed") from exc

    def match_embedding(self, query_vec: np.ndarray, threshold: float = None) -> Tuple[bool, str, float, float, Optional[int]]:
        """
        Match a query vector against known enrolled matrix using Cosine Distance.
        Returns: (is_match, name, confidence, match_distance, identity_id)
        """
        threshold = self.threshold if threshold is None else threshold

        query_vec = np.asarray(query_vec, dtype=np.float32)
        if query_vec.shape != (config.EMBEDDING_SIZE,) or not np.isfinite(query_vec).all() or np.linalg.norm(query_vec) <= 1e-10:
            return False, "Unknown", 0.0, 2.0, None
        if not np.isfinite(threshold) or not 0 < threshold < 2:
            raise ValueError("Cosine threshold must be between 0 and 2")

        with self.lock:
            if len(self.known_matrix) == 0:
                return False, "Unknown", 0.0, 2.0, None

            # Closest face of each person, so the runner-up is always somebody else.
            distances = np.minimum.reduceat(batch_cosine_distances(self.known_matrix, query_vec), self.known_starts)
            best_idx = int(np.argmin(distances))
            min_dist = float(distances[best_idx])

            # A nearest neighbour is only a candidate, never an automatic assignment.
            # Reject tied/near-tied identities regardless of database ordering.
            runner_up = float(np.partition(distances, 1)[1]) if len(distances) > 1 else float("inf")
            if min_dist <= threshold and runner_up - min_dist >= config.RECOGNITION_MIN_MARGIN:
                name = self.known_names[best_idx]
                ident_id = self.known_ids[best_idx]
                # Display score only; not a calibrated probability or a policy threshold
                confidence = max(0.0, min(1.0, 1.0 - (min_dist / (threshold * 1.5))))
                return True, name, confidence, min_dist, ident_id
            else:
                confidence = 0.0
                return False, "Unknown", confidence, min_dist, None

    def verify(self, face, person_id) -> bool:
        """Compare a face with one person only."""
        with self.lock:
            if person_id not in self.known_ids:
                return False
            place = self.known_ids.index(person_id)
            end = self.known_starts[place + 1] if place + 1 < len(self.known_starts) else None
            distances = batch_cosine_distances(self.known_matrix[self.known_starts[place]:end], np.asarray(face.encoding, dtype=np.float32))
        return float(distances.min()) <= self.threshold

    def process_frame(self, frame_bgr: np.ndarray) -> List[RecognizedFace]:
        """Run full detection and verification pipeline on a frame."""
        t_start = time.monotonic()
        detections = self.detect_and_extract(frame_bgr)
        results: List[RecognizedFace] = []

        for box, embedding in detections:
            is_match, name, conf, dist, ident_id = self.match_embedding(embedding)
            t_infer = (time.monotonic() - t_start) * 1000.0

            results.append(RecognizedFace(
                box=box,
                encoding=embedding,
                name=name,
                confidence=conf,
                match_distance=dist,
                is_match=is_match,
                identity_id=ident_id,
                inference_time_ms=t_infer
            ))

        total_latency = (time.monotonic() - t_start) * 1000.0
        return results


# ============================================================================
# MULTI-THREADED PRODUCER-CONSUMER QUEUE & WORKERS
# ============================================================================

class FrameQueue:
    """Thread-safe queue with drop-oldest policy to prevent latency buildup under load."""
    def __init__(self, maxsize: int = config.FRAME_QUEUE_SIZE):
        self.queue: Queue = Queue(maxsize=maxsize)
        self.lock = threading.Lock()
        self.dropped_count = 0

    def put(self, frame: np.ndarray, frame_id: int, delivered_at=None):
        with self.lock:
            if self.queue.full():
                try:
                    self.queue.get_nowait()
                    self.dropped_count += 1
                except Empty:
                    pass
            self.queue.put((frame, frame_id) if delivered_at is None else (frame, frame_id, delivered_at))

    def get(self, timeout: float = 0.2) -> Optional[Tuple[np.ndarray, int]]:
        try:
            return self.queue.get(timeout=timeout)
        except Empty:
            return None

    def qsize(self) -> int:
        return self.queue.qsize()


class RecognitionWorker(threading.Thread):
    """
    Dedicated worker thread consuming frames from FrameQueue.
    Executes inference and logs every decision into SQLite.
    """

    def __init__(self, worker_id: int, queue: FrameQueue, engine: RecognitionEngine,
                 db_manager: DatabaseManager, session_id: str, runtime=None):
        super().__init__(name=f"RecognitionWorker-{worker_id}", daemon=True)
        self.runtime = runtime
        self.worker_id = worker_id
        self.queue = queue
        self.engine = engine
        self.db_manager = db_manager
        self.session_id = session_id
        self.running = False
        self.last_error = None
        with engine.lock:
            if engine.decision_coordinator is None:
                from .access import DecisionCoordinator
                engine.decision_coordinator = DecisionCoordinator(db_manager)
            self.coordinator = engine.decision_coordinator

    def run(self):
        self.running = True
        logger.info(f"Recognition Worker {self.worker_id} started.")

        while self.running:
            item = self.queue.get(timeout=0.2)
            if item is None:
                continue

            frame, frame_id = item[:2]
            delivered_at = item[2] if len(item) > 2 else time.monotonic()
            if self.runtime and self.runtime.discard_stale(delivered_at):
                continue
            try:
                started = time.monotonic()
                results = self.engine.process_frame(frame)
                if self.runtime:
                    self.runtime.complete(frame_id, delivered_at, started, results, frame)
                    continue
                self.coordinator.apply_frame(results, frame_id, self.session_id, frame)
                self.engine.overlay.update(results, latency_ms=max((f.inference_time_ms for f in results), default=0), frame_id=frame_id)
                self.last_error = None
            except Exception as e:
                self.last_error = str(e)
                if self.runtime:
                    self.runtime.fail(str(e))
                    self.running = False
                    continue
                self.engine.overlay.update([])
                logger.exception("Worker %s failed", self.worker_id)
                try:
                    self.coordinator.fault(frame_id, self.session_id, str(e))
                except Exception:
                    logger.exception("Could not persist pipeline failure")
                self.running = False

    def stop(self):
        self.running = False

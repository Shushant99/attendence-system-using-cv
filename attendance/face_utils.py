# attendance/face_utils.py
"""Face enrollment and recognition helpers.

Heavy libraries (TensorFlow / DeepFace) are imported lazily so the Django app,
management commands and tests start quickly and do not need a GPU stack.
"""

import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from django.conf import settings

logger = logging.getLogger('face_recognition')

MODEL_NAME = settings.FACE_MODEL_NAME
DIST_THRESHOLD = settings.FACE_DIST_THRESHOLD
MAX_SAMPLES = settings.FACE_MAX_SAMPLES_PER_STUDENT
MAX_FACES_PER_FRAME = 12

_cache_lock = threading.Lock()
_cache = {'signature': None, 'matrix': None, 'ids': None}


def enc_dir():
    """Directory holding embeddings (resolved lazily so tests can override MEDIA_ROOT)."""
    return Path(settings.MEDIA_ROOT) / 'encodings_deepface'


def _ensure_dir():
    directory = enc_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        if not os.access(directory, os.W_OK):
            logger.error('Encoding directory not writable: %s', directory)
            return False
        return True
    except OSError as exc:
        logger.error('Failed to create encoding directory: %s', exc)
        return False


def encoding_path(student_id):
    return enc_dir() / f'student_{student_id}_{MODEL_NAME}.npy'


def _deepface():
    from deepface import DeepFace  # heavy import, deferred on purpose
    return DeepFace


def _embed(image, enforce_detection, anti_spoofing=False):
    """Return a float32 embedding for an image path or BGR ndarray, or None.

    With anti_spoofing=True DeepFace raises SpoofDetected (a ValueError) for fake faces.
    """
    objs = _deepface().represent(
        img_path=image, model_name=MODEL_NAME, enforce_detection=enforce_detection,
        anti_spoofing=anti_spoofing,
    )
    if not objs:
        return None
    return np.asarray(objs[0]['embedding'], dtype=np.float32)


# ---------------------------------------------------------------------------
# Enrollment
# ---------------------------------------------------------------------------
def load_student_samples(student_id):
    """Return the student's stored embeddings as a (n, d) array (n may be 0)."""
    path = encoding_path(student_id)
    if not path.exists():
        return np.empty((0, 0), dtype=np.float32)
    arr = np.load(str(path))
    return arr.reshape(1, -1) if arr.ndim == 1 else arr  # legacy files hold a single 1-D vector


def count_samples(student_id):
    try:
        return int(load_student_samples(student_id).shape[0])
    except Exception:  # corrupt file - treat as not enrolled
        return 0


def add_sample(student, image_path):
    """Add one face sample for `student` from `image_path`. Returns True on success.

    A face must be detectable in the photo; photos without a face are rejected
    instead of storing a meaningless embedding.
    """
    try:
        if not _ensure_dir():
            return False
        if not image_path or not os.path.exists(image_path):
            logger.error('Photo file not found for student %s: %s', student.pk, image_path)
            return False

        try:
            emb = _embed(image_path, enforce_detection=True)
        except ValueError:
            logger.warning('No face detected in photo for student %s', student.pk)
            return False
        if emb is None:
            return False

        existing = load_student_samples(student.pk)
        if existing.size and existing.shape[1] == emb.shape[0]:
            matrix = np.vstack([existing, emb])[-MAX_SAMPLES:]
        else:
            matrix = emb.reshape(1, -1)
        np.save(str(encoding_path(student.pk)), matrix)
        invalidate_cache()
        logger.info('Saved face sample %d for student %s', matrix.shape[0], student.pk)
        return True
    except Exception:
        logger.exception('Exception adding face sample for student %s', student.pk)
        return False


def build_embedding_for_student(student):
    """Create an embedding from the student's main uploaded photo."""
    if not student.photo:
        logger.warning('Student %s has no photo', student.pk)
        return False
    return add_sample(student, str(student.photo.path))


def delete_embeddings(student_id):
    """Remove all stored face data for a student."""
    try:
        encoding_path(student_id).unlink(missing_ok=True)
    except OSError:
        logger.exception('Could not delete encodings for student %s', student_id)
        return False
    invalidate_cache()
    return True


# ---------------------------------------------------------------------------
# Loading (cached)
# ---------------------------------------------------------------------------
def invalidate_cache():
    with _cache_lock:
        _cache.update(signature=None, matrix=None, ids=None)


def _signature():
    directory = enc_dir()
    if not directory.exists():
        return ()
    return tuple(
        sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in directory.glob(f'student_*_{MODEL_NAME}.npy'))
    )


def load_known_faces(student_ids=None):
    """Return (matrix[n, d], ids[n]) with one row per stored sample.

    Results are cached in memory and refreshed when the files on disk change, so
    recognising a frame no longer re-reads every .npy file.
    Pass `student_ids` to restrict matching (e.g. to one classroom).
    """
    if not _ensure_dir():
        return np.empty((0, 0), dtype=np.float32), []

    sig = _signature()
    with _cache_lock:
        if _cache['signature'] != sig or _cache['matrix'] is None:
            rows, ids = [], []
            for path in sorted(enc_dir().glob(f'student_*_{MODEL_NAME}.npy')):
                try:
                    sid = int(path.name.split('_')[1])
                    arr = np.load(str(path))
                    arr = arr.reshape(1, -1) if arr.ndim == 1 else arr
                    for row in arr:
                        rows.append(row)
                        ids.append(sid)
                except Exception:
                    logger.exception('Failed to load encoding file %s', path)
            matrix = np.stack(rows).astype(np.float32) if rows else np.empty((0, 0), dtype=np.float32)
            _cache.update(signature=sig, matrix=matrix, ids=ids)
        matrix, ids = _cache['matrix'], list(_cache['ids'])

    if student_ids is not None and ids:
        allowed = set(student_ids)
        keep = [i for i, sid in enumerate(ids) if sid in allowed]
        return (matrix[keep] if keep else np.empty((0, 0), dtype=np.float32)), [ids[i] for i in keep]
    return matrix, ids


# ---------------------------------------------------------------------------
# Recognition
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _detector():
    detector = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
    if detector.empty():
        raise RuntimeError('Could not load the Haar cascade face detector')
    return detector


def match_embedding(emb, matrix, ids, threshold=None):
    """Best match for one embedding. Returns (student_id | None, cosine_distance | None)."""
    if matrix is None or len(ids) == 0 or matrix.shape[1] != emb.shape[0]:
        return None, None
    threshold = DIST_THRESHOLD if threshold is None else threshold
    sims = (matrix @ emb) / (np.linalg.norm(matrix, axis=1) * np.linalg.norm(emb) + 1e-8)
    dists = 1.0 - sims
    best = int(np.argmin(dists))
    best_dist = float(dists[best])
    return (ids[best] if best_dist < threshold else None), best_dist


def detect_faces(frame):
    """Return the largest faces in a BGR frame as [(x, y, w, h), ...]."""
    # NB: no histogram equalisation - it was tested and made Haar detection fail on frames with
    # large flat areas. These parameters (scale 1.2, 5 neighbours) are the original, proven ones.
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    faces = _detector().detectMultiScale(gray, scaleFactor=1.2, minNeighbors=5, minSize=(40, 40))
    faces = sorted((tuple(int(v) for v in f) for f in faces), key=lambda f: f[2] * f[3], reverse=True)
    return faces[:MAX_FACES_PER_FRAME]


def recognize_faces(frame, matrix, ids, threshold=None):
    """Detect and identify faces in a BGR frame.

    Returns a list of dicts: {box: [x, y, w, h], student_id: int | None, distance: float | None, spoof: bool}.
    """
    results = []
    if frame is None or frame.size == 0:
        return results

    for (x, y, w, h) in detect_faces(frame):
        pad = int(0.15 * max(w, h))
        y0, y1 = max(0, y - pad), min(frame.shape[0], y + h + pad)
        x0, x1 = max(0, x - pad), min(frame.shape[1], x + w + pad)
        crop = frame[y0:y1, x0:x1]  # DeepFace expects BGR, which is what OpenCV gives us
        entry = {'box': [x, y, w, h], 'student_id': None, 'distance': None, 'spoof': False}
        try:
            emb = _embed(crop, enforce_detection=False, anti_spoofing=settings.FACE_ANTI_SPOOFING)
        except Exception as exc:
            if type(exc).__name__ == 'SpoofDetected':
                entry['spoof'] = True
                logger.warning('Spoof attempt detected (photo/screen shown to camera)')
            else:
                logger.warning('DeepFace failed on a detected face: %s', exc)
            emb = None
        if emb is not None:
            entry['student_id'], entry['distance'] = match_embedding(emb, matrix, ids, threshold)
        results.append(entry)
    return results

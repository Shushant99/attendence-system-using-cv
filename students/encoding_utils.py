# students/encoding_utils.py

import logging

from attendance.face_utils import add_sample, build_embedding_for_student

logger = logging.getLogger('face_recognition')


def create_encodings_for_student(student):
    """
    Build a face embedding from a student's main photo.
    The source photo is deleted only after the embedding has been saved successfully.
    """
    if not build_embedding_for_student(student):
        return False

    student.photo.delete(save=True)
    return True


def add_extra_samples(student, uploaded_files):
    """Create embeddings from extra uploaded photos (several angles improve accuracy).

    Each upload is stored as a StudentImage only while it is being processed and is
    deleted afterwards, matching the project's "no photos kept" privacy rule.
    Returns (added, failed) counts.
    """
    from .models import StudentImage

    added = failed = 0
    for upload in uploaded_files:
        image = StudentImage.objects.create(student=student, image=upload)
        try:
            ok = add_sample(student, image.image.path)
        finally:
            if image.pk:
                image.image.delete(save=False)
                image.delete()
        added += ok
        failed += (not ok)
    return added, failed

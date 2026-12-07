from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Student


@receiver(post_delete, sender=Student)
def remove_face_data(sender, instance, **kwargs):
    """Deleting a student must also delete their stored face embeddings (privacy)."""
    from attendance.face_utils import delete_embeddings

    delete_embeddings(instance.pk)

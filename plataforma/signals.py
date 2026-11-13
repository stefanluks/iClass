from django.conf import settings
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import Profile, SpecialEventSubmission, StudentSubmission


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_profile(sender, instance, created, **kwargs):
    del sender, kwargs
    if created:
        Profile.objects.create(user=instance)


@receiver(post_delete, sender=StudentSubmission)
def delete_submission_attachment(sender, instance, **kwargs):
    del sender, kwargs
    if instance.attachment:
        instance.attachment.delete(save=False)


@receiver(post_delete, sender=SpecialEventSubmission)
def delete_special_event_submission_attachment(sender, instance, **kwargs):
    del sender, kwargs
    if instance.attachment:
        instance.attachment.delete(save=False)

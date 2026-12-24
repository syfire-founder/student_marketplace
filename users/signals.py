from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import ListingImage


@receiver(pre_save, sender=ListingImage)
def remember_old_listing_image(sender, instance, **kwargs):
    """
    Remember the previous image before an existing record is updated.
    """
    instance._old_image_file = None

    if not instance.pk:
        return

    update_fields = kwargs.get("update_fields")

    if update_fields is not None and "image" not in update_fields:
        return

    old_image_name = (
        ListingImage.objects
        .filter(pk=instance.pk)
        .values_list("image", flat=True)
        .first()
    )

    if old_image_name and old_image_name != instance.image.name:
        instance._old_image_file = (
            instance.image.storage,
            old_image_name,
        )


@receiver(post_save, sender=ListingImage)
def delete_replaced_listing_image(sender, instance, **kwargs):
    """
    Delete the previous physical file after the replacement is committed.
    """
    old_image_file = getattr(instance, "_old_image_file", None)

    if not old_image_file:
        return

    storage, old_image_name = old_image_file

    transaction.on_commit(
        lambda: storage.delete(old_image_name)
    )

    instance._old_image_file = None


@receiver(post_delete, sender=ListingImage)
def delete_listing_image_file(sender, instance, **kwargs):
    """
    Delete the physical image file after its database record
    has been successfully deleted.
    """
    if not instance.image:
        return

    storage = instance.image.storage
    image_name = instance.image.name

    if image_name:
        transaction.on_commit(
            lambda: storage.delete(image_name)
        )
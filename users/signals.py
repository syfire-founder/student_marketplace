import logging

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from .models import ListingImage, Message


logger = logging.getLogger(__name__)


def _delete_file_if_unreferenced(storage, file_name, using, model, field_name):
    """
    Delete a physical file only when no database record references it.
    Log database and storage failures without breaking commit callbacks.
    """
    try:
        is_referenced = (
            model.objects
            .using(using)
            .filter(**{field_name: file_name})
            .exists()
        )

        if not is_referenced:
            storage.delete(file_name)

    except Exception:
        logger.exception(
            "Failed to clean up unreferenced file: %s",
            file_name,
        )


# ============================================================
# LISTING IMAGE CLEANUP
# ============================================================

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

    using = kwargs.get("using") or instance._state.db or "default"

    old_image_name = (
        ListingImage.objects
        .using(using)
        .filter(pk=instance.pk)
        .values_list("image", flat=True)
        .first()
    )

    new_image_name = instance.image.name if instance.image else None

    if old_image_name and old_image_name != new_image_name:
        instance._old_image_file = (
            instance.image.storage,
            old_image_name,
            using,
        )


@receiver(post_save, sender=ListingImage)
def delete_replaced_listing_image(sender, instance, **kwargs):
    """
    Delete a replaced physical image after commit if unreferenced.
    """
    old_image_file = getattr(instance, "_old_image_file", None)

    if not old_image_file:
        return

    storage, old_image_name, using = old_image_file

    transaction.on_commit(
        lambda: _delete_file_if_unreferenced(
            storage,
            old_image_name,
            using,
            ListingImage,
            "image",
        ),
        using=using,
    )

    instance._old_image_file = None


@receiver(post_delete, sender=ListingImage)
def delete_listing_image_file(sender, instance, **kwargs):
    """
    Delete a physical image after commit only if no records use it.
    """
    if not instance.image:
        return

    storage = instance.image.storage
    image_name = instance.image.name
    using = kwargs.get("using") or instance._state.db or "default"

    if image_name:
        transaction.on_commit(
            lambda: _delete_file_if_unreferenced(
                storage,
                image_name,
                using,
                ListingImage,
                "image",
            ),
            using=using,
        )


# ============================================================
# MESSAGE ATTACHMENT CLEANUP
# ============================================================

@receiver(pre_save, sender=Message)
def remember_old_message_attachment(sender, instance, **kwargs):
    """
    Remember the previous attachment before a message is updated.
    """
    instance._old_message_attachment = None

    if not instance.pk:
        return

    update_fields = kwargs.get("update_fields")

    if update_fields is not None and "attachment" not in update_fields:
        return

    using = kwargs.get("using") or instance._state.db or "default"

    old_attachment_name = (
        Message.objects
        .using(using)
        .filter(pk=instance.pk)
        .values_list("attachment", flat=True)
        .first()
    )

    new_attachment_name = (
        instance.attachment.name
        if instance.attachment
        else None
    )

    if old_attachment_name and old_attachment_name != new_attachment_name:
        instance._old_message_attachment = (
            instance._meta.get_field("attachment").storage,
            old_attachment_name,
            using,
        )


@receiver(post_save, sender=Message)
def delete_replaced_message_attachment(sender, instance, **kwargs):
    """
    Delete a replaced attachment after commit if no message references it.
    """
    old_attachment = getattr(
        instance,
        "_old_message_attachment",
        None,
    )

    if not old_attachment:
        return

    storage, old_attachment_name, using = old_attachment

    transaction.on_commit(
        lambda: _delete_file_if_unreferenced(
            storage,
            old_attachment_name,
            using,
            Message,
            "attachment",
        ),
        using=using,
    )

    instance._old_message_attachment = None


@receiver(post_delete, sender=Message)
def delete_message_attachment(sender, instance, **kwargs):
    """
    Delete a message attachment after commit if no messages reference it.
    """
    if not instance.attachment:
        return

    storage = instance.attachment.storage
    attachment_name = instance.attachment.name
    using = kwargs.get("using") or instance._state.db or "default"

    if attachment_name:
        transaction.on_commit(
            lambda: _delete_file_if_unreferenced(
                storage,
                attachment_name,
                using,
                Message,
                "attachment",
            ),
            using=using,
        )

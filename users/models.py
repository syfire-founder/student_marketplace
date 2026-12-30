import logging

from django.db import models, router, transaction
from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.db.models import Q


logger = logging.getLogger(__name__)


class Category(models.Model):
    name = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name

class School(models.Model):
    name = models.CharField(max_length=255, unique=True)
    location = models.CharField(max_length=255, blank=True, default="")
    is_active = models.BooleanField(default=True)
    def __str__(self):
        return self.name


class CampusLocation(models.Model):
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        related_name="campus_locations",
    )
    name = models.CharField(max_length=100)
    is_other = models.BooleanField(default=False)

    class Meta:
        ordering = ["name"]
        unique_together = [("school", "name")]

    def __str__(self):
        return f"{self.name} ({self.school.name})"

class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    school = models.ForeignKey(
    School,
    on_delete=models.CASCADE,
    null=True,
    blank=True
)

    def __str__(self):
        school_name = self.school.name if self.school_id else "School not selected"
        return f"{self.user.username} - {school_name}"


class BusinessProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    name = models.CharField(max_length=255)
    logo = models.ImageField(upload_to="business_logos/", blank=True, null=True)
    description = models.TextField(blank=True)
    is_suspended = models.BooleanField(default=False)

    category = models.ForeignKey(
        Category,
        on_delete=models.PROTECT
    )
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE
        )
    campus_location = models.ForeignKey(
        CampusLocation,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="businesses",
    )
    location_details = models.CharField(max_length=255, blank=True)

    @property
    def location_label(self):
        if self.campus_location is None:
            return "Location not set"
        if self.campus_location.is_other and self.location_details.strip():
            return f"Other: {self.location_details.strip()}"
        return self.campus_location.name

    def __str__(self):
        return self.name





class Product(models.Model):

    PRODUCT = "product"
    SERVICE = "service"

    LISTING_TYPE_CHOICES = [
        (PRODUCT, "Product"),
        (SERVICE, "Service"),
    ]

    listing_type = models.CharField(
        max_length=10,
        choices=LISTING_TYPE_CHOICES,
        default=PRODUCT
    )

    business = models.ForeignKey(
        BusinessProfile,
        on_delete=models.CASCADE,
        related_name="products"
    )

    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="products"
    )

    name = models.CharField(max_length=255)

    description = models.TextField(blank=True)

    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True
    )

    is_available = models.BooleanField(default=True)

    is_private = models.BooleanField(
        default=False,
        db_index=True
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name



class ListingImage(models.Model):

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="images"
    )

    image = models.ImageField(upload_to="listing_images/")

    uploaded_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        old_image_name = None

        if self.pk:
            using = kwargs.get("using") or self._state.db or "default"

            old_image_name = (
                type(self).objects
                .using(using)
                .filter(pk=self.pk)
                .values_list("image", flat=True)
                .first()
            )

        # Capture this before super().save(), because Django commits
        # the uploaded file to storage during the save process.
        is_new_upload = bool(
            self.image and not self.image._committed
        )
        storage = self.image.storage if self.image else None

        try:
            return super().save(*args, **kwargs)

        except Exception:
            new_image_name = self.image.name if self.image else None

            if (
                is_new_upload
                and new_image_name
                and new_image_name != old_image_name
            ):
                try:
                    storage.delete(new_image_name)
                except Exception:
                    # Preserve the original database/save exception.
                    pass

            raise

    def __str__(self):
        return f"image for {self.product.name}"

class Review(models.Model):
    business = models.ForeignKey(
        BusinessProfile,
        on_delete=models.CASCADE,
        related_name="reviews"
    )

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="reviews"
    )

    rating = models.PositiveSmallIntegerField()

    comment = models.TextField(
        blank=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["business", "user"],
                name="one_review_per_user_per_business"
            )
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.username} - {self.business.name} ({self.rating})"


@receiver(post_save, sender=User)
def save_user_profile(sender, instance, **kwargs):
    if hasattr(instance, 'userprofile'):
        instance.userprofile.save()

class ProductFavorite(models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="favorite_products"
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="favorited_by"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "product"],
                name="unique_product_favorite"
            )
        ]

    def __str__(self):
        return f"{self.user.username} ❤️ {self.product.name}"


class BusinessFollow(models.Model):
    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="followed_businesses"
    )

    business = models.ForeignKey(
        BusinessProfile,
        on_delete=models.CASCADE,
        related_name="followers"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "business"],
                name="unique_business_follow"
            )
        ]

    def __str__(self):
        return f"{self.user.username} follows {self.business.name}"


class CommunityMembership(models.Model):
    """A user who joined a business community while following that business."""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="community_memberships",
    )
    business = models.ForeignKey(
        BusinessProfile,
        on_delete=models.CASCADE,
        related_name="community_memberships",
    )
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "business"],
                name="unique_community_membership",
            )
        ]


class CommunityPost(models.Model):
    IMAGE = "image"
    VIDEO = "video"
    MEDIA_TYPES = [(IMAGE, "Image"), (VIDEO, "Video")]

    business = models.ForeignKey(
        BusinessProfile,
        on_delete=models.CASCADE,
        related_name="community_posts",
    )
    author = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="community_posts",
    )
    message = models.TextField(blank=True)
    media = models.FileField(upload_to="community_posts/", blank=True, null=True)
    media_type = models.CharField(max_length=10, choices=MEDIA_TYPES, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.business.name} community update ({self.pk})"


class ProductView(models.Model):
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name="views"
    )

    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="product_views"
    )

    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-viewed_at"]

    def __str__(self):
        username = self.user.username if self.user else "Anonymous"
        return f"{username} viewed {self.product.name}"


class BusinessProfileVisit(models.Model):
    """The most recent time a signed-in user opened a business profile."""

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="business_profile_visits",
    )
    business = models.ForeignKey(
        BusinessProfile,
        on_delete=models.CASCADE,
        related_name="profile_visits",
    )
    viewed_at = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "business"],
                name="unique_business_profile_visit",
            )
        ]
        ordering = ["-viewed_at"]


class AppVisit(models.Model):
    """A signed-in user's visit to the app home screen."""

    user = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="app_visits",
    )
    visited_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-visited_at"]

    def __str__(self):
        username = self.user.username if self.user else "Deleted user"
        return f"{username} visited the app at {self.visited_at}"


class PendingRegistration(models.Model):
    username = models.CharField(max_length=150, unique=True)
    email = models.EmailField(unique=True)
    password_hash = models.CharField(max_length=128)
    school = models.ForeignKey(
        School,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField(db_index=True)
    last_sent_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)


class AccountRecoveryCode(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="account_recovery_code",
    )
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField(db_index=True)
    last_sent_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)

class Conversation(models.Model):
    participants = models.ManyToManyField(
        User,
        related_name="conversations"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def has_participant(self, user):
        return self.participants.filter(id=user.id).exists()

    def __str__(self):
        return f"Conversation {self.pk}"


class Message(models.Model):
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name="messages"
    )

    reply_to = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="replies",
    )

    product = models.ForeignKey(
        Product,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="messages"
    )

    sender = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="sent_messages"
    )

    text = models.TextField(blank=True)

    attachment = models.FileField(
        upload_to="message_attachments/",
        blank=True,
        null=True,
    )

    attachment_type = models.CharField(
        max_length=10,
        choices=[("photo", "Photo"), ("video", "Video")],
        blank=True,
    )

    is_read = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def save(self, *args, **kwargs):
        using = (
            kwargs.get("using")
            or self._state.db
            or router.db_for_write(type(self), instance=self)
        )

        old_attachment_name = None

        if self.pk:
            old_attachment_name = (
                type(self).objects
                .using(using)
                .filter(pk=self.pk)
                .values_list("attachment", flat=True)
                .first()
            )

        try:
            with transaction.atomic(using=using):
                super().save(*args, **kwargs)

                self.conversation.save(
                    using=using,
                    update_fields=["updated_at"],
                )

        except Exception:
            new_attachment_name = (
                self.attachment.name if self.attachment else None
            )

            if (
                new_attachment_name
                and new_attachment_name != old_attachment_name
            ):
                try:
                    attachment_field = self._meta.get_field("attachment")
                    still_referenced = (
                        type(self).objects
                        .using(using)
                        .filter(attachment=new_attachment_name)
                        .exists()
                    )

                    if not still_referenced:
                        attachment_field.storage.delete(new_attachment_name)

                except Exception:
                    logger.exception(
                        "Failed to clean up message attachment after save failure: %s",
                        new_attachment_name,
                    )

            raise

    def __str__(self):
        return f"{self.sender.username}: {self.text[:30]}"

class ConversationPair(models.Model):
    user_low = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="conversation_pairs_low"
    )

    user_high = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="conversation_pairs_high"
    )

    conversation = models.OneToOneField(
        Conversation,
        on_delete=models.CASCADE,
        related_name="pair_record"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user_low", "user_high"],
                name="unique_conversation_user_pair"
            )
        ]

    def __str__(self):
        return f"{self.user_low_id} - {self.user_high_id}"

class Notification(models.Model):

    FAVORITE = "favorite"
    FOLLOW = "follow"
    REVIEW = "review"
    MESSAGE = "message"
    REPORT = "report"

    NOTIFICATION_TYPES = [
        (FAVORITE, "Favorite"),
        (FOLLOW, "Follow"),
        (REVIEW, "Review"),
        (MESSAGE, "Message"),
        (REPORT, "Report"),
    ]

    recipient = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="notifications"
    )

    sender = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="sent_notifications"
    )

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications"
    )

    notification_type = models.CharField(
        max_length=20,
        choices=NOTIFICATION_TYPES
    )

    message = models.CharField(max_length=255)

    is_read = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.sender} -> {self.recipient}"

class Report(models.Model):
    PRODUCT = "product"
    BUSINESS = "business"

    PENDING = "pending"
    ACTION_TAKEN = "action_taken"
    REVIEWED = "reviewed"
    DISMISSED = "dismissed"

    REVIEW_STATUSES = [
        (PENDING, "Pending review"),
        (ACTION_TAKEN, "Action taken"),
        (REVIEWED, "Reviewed"),
        (DISMISSED, "Dismissed"),
    ]

    REPORT_TYPES = [
        (PRODUCT, "Product"),
        (BUSINESS, "Business"),
    ]

    reporter = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="reports"
    )

    report_type = models.CharField(
        max_length=20,
        choices=REPORT_TYPES
    )

    product = models.ForeignKey(
        Product,
        null=True,
        blank=True,
        on_delete=models.CASCADE
    )

    business = models.ForeignKey(
        BusinessProfile,
        null=True,
        blank=True,
        on_delete=models.CASCADE
    )

    reason = models.TextField()

    PRIORITY_NORMAL = "normal"
    PRIORITY_CRITICAL = "critical"

    PRIORITY_CHOICES = [
        (PRIORITY_NORMAL, "Normal"),
        (PRIORITY_CRITICAL, "Critical"),
    ]

    priority = models.CharField(
        max_length=10,
        choices=PRIORITY_CHOICES,
        default=PRIORITY_NORMAL,
        db_index=True,
    )
    priority_changed_at = models.DateTimeField(
        null=True,
        blank=True,
    )
    priority_changed_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="priority_changed_reports",
    )

    review_status = models.CharField(
        max_length=20,
        choices=REVIEW_STATUSES,
        default=PENDING,
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_reports",
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["reporter", "product"],
                condition=Q(
                    review_status="pending",
                    product__isnull=False,
                ),
                name="unique_pending_product_report_per_user",
            ),
            models.UniqueConstraint(
                fields=["reporter", "business"],
                condition=Q(
                    review_status="pending",
                    business__isnull=False,
                ),
                name="unique_pending_business_report_per_user",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        report_type="product",
                        product__isnull=False,
                        business__isnull=True,
                    )
                    | Q(
                        report_type="business",
                        business__isnull=False,
                        product__isnull=True,
                    )
                ),
                name="report_valid_target",
            ),
            models.CheckConstraint(
                condition=Q(
                    review_status__in=[
                        "pending",
                        "action_taken",
                        "reviewed",
                        "dismissed",
                    ]
                ),
                name="report_valid_status",
            ),
            models.CheckConstraint(
                condition=Q(
                    priority__in=["normal", "critical"]
                ),
                name="report_valid_priority",
            ),
        ]

    def __str__(self):
        return f"{self.reporter.username} reported {self.report_type}"


class BusinessSuspension(models.Model):
    """
    Permanent audit history for administrator-initiated business suspensions.
    The current suspension state remains on BusinessProfile.is_suspended.
    """

    business = models.ForeignKey(
        BusinessProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="suspension_history",
    )
    business_name = models.CharField(max_length=255)
    school = models.ForeignKey(
        School,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="business_suspension_history",
    )
    school_name = models.CharField(max_length=255, blank=True)

    suspended_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="business_suspensions_created",
    )
    # Empty only for reconstructed records where the original reason
    # cannot be established from reliable historical evidence.
    reason = models.TextField(blank=True)
    suspended_at = models.DateTimeField(null=True, blank=True)

    is_legacy_import = models.BooleanField(default=False)
    is_reconciled = models.BooleanField(default=False)
    reconciled_at = models.DateTimeField(null=True, blank=True)
    reconciled_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="business_suspensions_reconciled",
    )
    reconciliation_note = models.TextField(blank=True)

    unsuspended_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="business_suspensions_reversed",
    )
    unsuspended_at = models.DateTimeField(null=True, blank=True)
    unsuspension_reason = models.TextField(blank=True)

    class Meta:
        ordering = ["-suspended_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["business"],
                condition=Q(
                    business__isnull=False,
                    unsuspended_at__isnull=True,
                ),
                name="unique_active_business_suspension",
            ),
        ]

    def __str__(self):
        return f"{self.business_name} suspension ({self.suspended_at})"


class AdminProfile(models.Model):
    SUPER_ADMIN = "super_admin"
    SCHOOL_ADMIN = "school_admin"

    ROLE_CHOICES = [
        (SUPER_ADMIN, "Super Admin"),
        (SCHOOL_ADMIN, "School Admin"),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name="admin_profile",
    )

    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
    )

    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_admin_profiles",
    )

    schools = models.ManyToManyField(
        School,
        through="AdminSchoolAssignment",
        related_name="admin_profiles",
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["role"],
                condition=Q(role="super_admin", is_active=True),
                name="unique_single_super_admin",
            ),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.get_role_display()}"


class AdminSchoolAssignment(models.Model):
    admin_profile = models.ForeignKey(
        AdminProfile,
        on_delete=models.CASCADE,
        related_name="school_assignments",
    )

    school = models.ForeignKey(
        School,
        on_delete=models.PROTECT,
        related_name="admin_assignments",
    )

    assigned_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_school_admin_assignments",
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["admin_profile", "school"],
                name="unique_admin_school_assignment",
            ),
        ]

    def __str__(self):
        return f"{self.admin_profile.user.username} - {self.school.name}"



# Create your models here.

class BluuRequest(models.Model):
    requester = models.ForeignKey(User, on_delete=models.CASCADE, related_name="bluu_requests")
    school = models.ForeignKey(School, on_delete=models.CASCADE)
    description = models.TextField()
    fingerprint = models.CharField(max_length=64)
    status = models.CharField(max_length=12, default="searching")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()


class BluuInvitation(models.Model):
    request = models.ForeignKey(BluuRequest, on_delete=models.CASCADE, related_name="invitations")
    business = models.ForeignKey(BusinessProfile, on_delete=models.CASCADE)
    status = models.CharField(max_length=12, default="pending")
    conversation = models.ForeignKey(Conversation, null=True, blank=True, on_delete=models.SET_NULL)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["request", "business"], name="unique_bluu_invitation")]

class BluuUpdate(models.Model):
    kind = models.CharField(max_length=20, default="info")
    invitation = models.ForeignKey(BluuInvitation, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="updates")
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name="bluu_updates")
    text = models.TextField()
    request = models.ForeignKey(BluuRequest, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    is_read = models.BooleanField(default=False)

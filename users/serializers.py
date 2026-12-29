import warnings

import av

from PIL import Image, UnidentifiedImageError
from .models import AdminProfile, AdminSchoolAssignment
from django.db import transaction
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from .models import BusinessProfile, Product
from .models import ListingImage
from .models import Category
from django.contrib.auth.models import User
from .models import UserProfile, School, CampusLocation
from .models import (
    ProductFavorite,
    BusinessFollow,
)
from .models import (
    Review,
    Notification,
    CommunityMembership,
    CommunityPost,
)
from django.db.models import Avg
from django.urls import reverse
from .models import Conversation, Message, ProductView, Report

class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = '__all__'

    def validate_name(self, value):
        value = value.strip().title()

        if Category.objects.filter(name__iexact=value).exists():
            raise serializers.ValidationError(
                "A category with this name already exists."
                )

        return value

class BusinessProfileSerializer(serializers.ModelSerializer):
    products = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()
    category_name = serializers.CharField(
        source="category.name",
        read_only=True
    )

    school = serializers.PrimaryKeyRelatedField(
        read_only=True
    )

    school_name = serializers.CharField(
        source="school.name",
        read_only=True
    )

    campus_location = serializers.PrimaryKeyRelatedField(
        queryset=CampusLocation.objects.all(),
        required=False,
        allow_null=True,
    )
    campus_location_name = serializers.CharField(
        source="campus_location.name",
        read_only=True,
        allow_null=True,
    )
    location_label = serializers.CharField(read_only=True)
    location_details = serializers.CharField(
        required=False,
        allow_blank=True,
        max_length=255,
    )

    class Meta:
        model = BusinessProfile
        fields = [
            "id",
            "name",
            "logo",
            "description",
            "category",
            "category_name",
            "school",
            "school_name",
            "campus_location",
            "campus_location_name",
            "location_details",
            "location_label",
            "products",
            "is_owner",
        ]

        read_only_fields = [
            "id",
            "school",
            "school_name",
            "category_name",
            "campus_location_name",
            "location_label",
            "is_owner",
        ]

    def validate(self, attrs):
        request = self.context.get("request")

        if self.instance is not None:
            # The existing business record determines its authoritative school.
            school = self.instance.school

            try:
                owner_school_id = request.user.userprofile.school_id
            except (AttributeError, UserProfile.DoesNotExist):
                owner_school_id = None

            # Fail closed if the owner's account and business disagree.
            if owner_school_id != self.instance.school_id:
                raise serializers.ValidationError({
                    "campus_location": (
                        "Your account school does not match this business. "
                        "Please contact support."
                    )
                })
        else:
            # During creation, the authenticated owner's school is authoritative.
            try:
                school = request.user.userprofile.school if request else None
            except (AttributeError, UserProfile.DoesNotExist):
                school = None

        location = attrs.get(
            "campus_location",
            self.instance.campus_location if self.instance is not None else None,
        )
        details = attrs.get(
            "location_details",
            self.instance.location_details if self.instance is not None else "",
        ).strip()

        if location is None:
            attrs["location_details"] = ""

            if school is not None and CampusLocation.objects.filter(
                school=school
            ).exists():
                raise serializers.ValidationError({
                    "campus_location": "Choose a location inside your school's campus."
                })

            return attrs

        if school is None or location.school_id != school.id:
            raise serializers.ValidationError({
                "campus_location": "Choose a location inside your business's school."
            })

        if location.is_other and not details:
            raise serializers.ValidationError({
                "location_details": "Specify the location inside your school campus."
            })

        if not location.is_other:
            attrs["location_details"] = ""

        return attrs

    def get_is_owner(self, obj):
        request = self.context.get("request")
        return bool(
            request
            and request.user.is_authenticated
            and obj.user_id == request.user.id
        )

    def get_products(self, obj):
        request = self.context.get("request")
        owned_by_request_user = bool(
            request
            and request.user.is_authenticated
            and obj.user_id == request.user.id
        )
        products = obj.products.all()
        if not owned_by_request_user:
            products = products.filter(
                is_available=True,
                is_private=False,
            )
        products = products.select_related(
            "business",
            "category",
        ).prefetch_related("images").order_by("-created_at")
        return ProductSerializer(
            products,
            many=True,
            context=self.context,
        ).data




class UserRegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True)
    email = serializers.EmailField(required=True, allow_blank=False)

    school = serializers.PrimaryKeyRelatedField(
        queryset=School.objects.all(),
        write_only=True,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = User
        fields = (
            "username",
            "email",
            "password",
            "school",
        )

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("An account already uses this email.")
        return value

    def create(self, validated_data):
        school = validated_data.pop("school", None)

        user = User.objects.create_user(
            username=validated_data["username"],
            email=validated_data.get("email"),
            password=validated_data["password"],
        )

        UserProfile.objects.create(
            user=user,
            school=school
        )

        return user

class ListingImageSerializer(serializers.ModelSerializer):

    class Meta:
        model = ListingImage
        fields = [
            "id",
            "product",
            "image",
            "uploaded_at",
        ]

        read_only_fields = [
            "id",
            "product",
            "uploaded_at",
        ]

    def validate_image(self, value):
        if value.size > 2 * 1024 * 1024:
            raise serializers.ValidationError(
                "Image too large. Maximum size is 2MB."
            )

        return value



class ProductSerializer(serializers.ModelSerializer):
    images = ListingImageSerializer(many=True, read_only=True)
    is_business_owner = serializers.SerializerMethodField()

    seller_id = serializers.IntegerField(
        source="business.user.id",
        read_only=True
    )

    business_name = serializers.CharField(
        source="business.name",
        read_only=True
    )

    category = serializers.PrimaryKeyRelatedField(
        queryset=Category.objects.all(),
        required=True,
        allow_null=False,
    )

    description = serializers.CharField(
        allow_blank=False,
        trim_whitespace=True,
    )

    category_name = serializers.CharField(
        source="category.name",
        read_only=True
    )

    school = serializers.IntegerField(
        source="business.school.id",
        read_only=True
    )

    school_name = serializers.CharField(
        source="business.school.name",
        read_only=True
    )

    business_location = serializers.CharField(
        source="business.location_label",
        read_only=True,
    )

    class Meta:
        model = Product
        fields = [
            "id",
            "listing_type",
            "name",
            "description",
            "price",
            "is_available",
            "is_private",
            "created_at",

            "business",
            "business_name",
            "seller_id",
            "is_business_owner",

            "category",
            "category_name",

            "school",
            "school_name",
            "business_location",

            "images",
        ]

        read_only_fields = [
            "id",
            "business",
            "business_name",
            "seller_id",
            "is_business_owner",
            "category_name",
            "school",
            "school_name",
            "business_location",
            "created_at",
        ]

    def get_is_business_owner(self, obj):
        request = self.context.get("request")
        return bool(
            request
            and request.user.is_authenticated
            and obj.business.user_id == request.user.id
        )



class SchoolSerializer(serializers.ModelSerializer):
    class Meta:
        model = School
        fields = '__all__'


class CampusLocationSerializer(serializers.ModelSerializer):
    school_name = serializers.CharField(source="school.name", read_only=True)

    class Meta:
        model = CampusLocation
        fields = ["id", "school", "school_name", "name", "is_other"]
        read_only_fields = ["id", "school_name"]







class ProductFavoriteSerializer(serializers.ModelSerializer):
    product = ProductSerializer(read_only=True)

    class Meta:
        model = ProductFavorite
        fields = ["id", "product", "created_at"]
        read_only_fields = ["id", "product", "created_at"]


class BusinessFollowSerializer(serializers.ModelSerializer):
    class Meta:
        model = BusinessFollow
        fields = [
            "id",
            "business",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
        ]

class UserProfileSerializer(serializers.ModelSerializer):
    user_id = serializers.IntegerField(
        source="user.id",
        read_only=True
    )

    username = serializers.CharField(
        source="user.username",
        read_only=True
    )

    email = serializers.EmailField(
        source="user.email",
        read_only=True
    )

    school_name = serializers.CharField(
        source="school.name",
        read_only=True
    )

    class Meta:
        model = UserProfile
        fields = [
            "id",
            "user_id",
            "username",
            "email",
            "school",
            "school_name",
        ]
        read_only_fields = [
            "id",
            "user_id",
            "username",
            "email",
            "school_name",
        ]





class ReviewSerializer(serializers.ModelSerializer):
    user = serializers.StringRelatedField(read_only=True)
    is_owner = serializers.SerializerMethodField()

    class Meta:
        model = Review
        fields = [
            "id",
            "business",
            "user",
            "is_owner",
            "rating",
            "comment",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "user",
            "is_owner",
            "created_at",
            "updated_at",
        ]

    def get_is_owner(self, obj):
        request = self.context.get("request")
        return bool(
            request
            and request.user.is_authenticated
            and obj.user_id == request.user.id
        )

    def validate_rating(self, value):
        if value < 1 or value > 5:
            raise serializers.ValidationError(
                "Rating must be between 1 and 5."
            )
        return value

    def validate(self, attrs):
        request = self.context["request"]

    # On create, business comes from the request.
    # On update, use the existing business.
        business = attrs.get(
            "business",
            self.instance.business if self.instance else None
        )

        if business.is_suspended:
            raise serializers.ValidationError(
                "You cannot review a suspended business profile."
            )

    # Users cannot review their own business.
        if business.user == request.user:
            raise serializers.ValidationError(
                "You cannot review your own business."
            )

    # One review per user per business.
        if (
            self.instance is None and
            Review.objects.filter(
                business=business,
                user=request.user
            ).exists()
        ):
           raise serializers.ValidationError(
            "You have already reviewed this business."
           )

        return attrs



class BusinessDashboardSerializer(serializers.Serializer):
    business = serializers.CharField()
    followers = serializers.IntegerField()
    products = serializers.IntegerField()
    reviews = serializers.IntegerField()
    average_rating = serializers.FloatField()
    favorites = serializers.IntegerField()
    total_views = serializers.IntegerField()
    top_products = serializers.ListField()
    trending_products = serializers.ListField(read_only=True)
    recent_reviews = serializers.ListField()


class ConversationSerializer(serializers.ModelSerializer):
    participants = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=User.objects.all()
    )
    other_participant = serializers.SerializerMethodField()
    latest_message = serializers.SerializerMethodField()
    unread_count = serializers.SerializerMethodField()

    def get_other_participant(self, obj):
        request = self.context.get("request")
        other_user = obj.participants.exclude(id=request.user.id).first()
        if other_user is None:
            return None
        return {
            "id": other_user.id,
            "username": other_user.username,
        }

    def get_latest_message(self, obj):
        message = obj.messages.select_related("sender").order_by("-created_at").first()
        if message is None:
            return None
        preview = message.text.strip()
        if not preview and message.attachment_type:
            preview = "Photo" if message.attachment_type == "photo" else "Video"
        return {
            "text": preview,
            "sender": message.sender.username,
            "is_mine": message.sender_id == self.context["request"].user.id,
            "created_at": message.created_at,
        }

    def get_unread_count(self, obj):
        user = self.context["request"].user
        return obj.messages.exclude(sender=user).filter(is_read=False).count()

    class Meta:
        model = Conversation
        fields = [
            "id",
            "participants",
            "other_participant",
            "latest_message",
            "unread_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
        ]

MESSAGE_PHOTO_FORMATS = {
    "jpg": {"JPEG"},
    "jpeg": {"JPEG"},
    "png": {"PNG"},
    "gif": {"GIF"},
    "webp": {"WEBP"},
}

MESSAGE_VIDEO_EXTENSIONS = {"mp4", "mov", "webm", "m4v"}


def validate_message_photo(attachment, extension):
    try:
        attachment.seek(0)

        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)

            image = Image.open(attachment)
            detected_format = image.format
            image.verify()

        if detected_format not in MESSAGE_PHOTO_FORMATS[extension]:
            raise serializers.ValidationError(
                {"attachment": "The photo contents do not match the file extension."}
            )

    except serializers.ValidationError:
        raise
    except (
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        raise serializers.ValidationError(
            {"attachment": "The uploaded photo is invalid or corrupted."}
        )
    finally:
        attachment.seek(0)


def validate_message_video(attachment, extension):
    try:
        attachment.seek(0)

        if extension == "webm":
            header = attachment.read(4096)

            if not header.startswith(b"\x1a\x45\xdf\xa3"):
                raise serializers.ValidationError({
                    "attachment": "The uploaded file is not a valid WebM container."
                })

            doctype_index = header.find(b"\x42\x82")

            if doctype_index < 0 or doctype_index + 3 > len(header):
                raise serializers.ValidationError({
                    "attachment": "The uploaded file does not identify itself as WebM."
                })

            length_byte = header[doctype_index + 2]
            mask = 0x80
            length = 1

            while length <= 8 and not (length_byte & mask):
                mask >>= 1
                length += 1

            if length > 8 or length_byte == 0:
                raise serializers.ValidationError({
                    "attachment": "The uploaded WebM header is invalid."
                })

            value_length = length_byte & (mask - 1)
            value_start = doctype_index + 2 + length
            value_end = value_start + value_length

            if value_end > len(header):
                raise serializers.ValidationError({
                    "attachment": "The uploaded WebM header is incomplete."
                })

            if header[value_start:value_end] != b"webm":
                raise serializers.ValidationError({
                    "attachment": "The uploaded file is not a WebM video."
                })

        attachment.seek(0)

        with av.open(attachment, mode="r") as container:
            detected_formats = set(container.format.name.split(","))

            if extension == "webm":
                format_matches = "webm" in detected_formats
            else:
                format_matches = bool(
                    detected_formats.intersection({"mov", "mp4"})
                )

            if not format_matches:
                raise serializers.ValidationError({
                    "attachment": "The video container does not match the file extension."
                })

            video_stream = next(
                (
                    stream
                    for stream in container.streams
                    if stream.type == "video"
                ),
                None,
            )

            if video_stream is None:
                raise serializers.ValidationError({
                    "attachment": "The uploaded file does not contain a video stream."
                })

            first_frame = next(
                container.decode(video=video_stream.index),
                None,
            )

            if first_frame is None:
                raise serializers.ValidationError({
                    "attachment": "The uploaded video contains no decodable video frames."
                })

    except serializers.ValidationError:
        raise
    except (
        av.error.FFmpegError,
        OSError,
        ValueError,
        EOFError,
    ):
        raise serializers.ValidationError({
            "attachment": "The uploaded video is invalid, corrupted, or unsupported."
        })
    finally:
        attachment.seek(0)


class MessageSerializer(serializers.ModelSerializer):
    sender = serializers.StringRelatedField(read_only=True)
    is_mine = serializers.SerializerMethodField()
    text = serializers.CharField(required=False, allow_blank=True)
    attachment = serializers.SerializerMethodField()
    attachment_upload = serializers.FileField(
        source="attachment",
        write_only=True,
        required=False,
        allow_null=True,
    )
    product_image = serializers.SerializerMethodField()
    reply_to_text = serializers.SerializerMethodField()
    reply_to_sender = serializers.SerializerMethodField()
    product_name = serializers.CharField(
        source="product.name",
        read_only=True,
        allow_null=True,
    )

    def get_attachment(self, obj):
        if not obj.attachment:
            return None
        request = self.context.get("request")
        path = reverse("message-attachment", kwargs={"pk": obj.pk})
        return request.build_absolute_uri(path) if request else path

    def get_product_image(self, obj):
        if not obj.product_id:
            return None

        listing_image = next(iter(obj.product.images.all()), None)
        if listing_image is None or not listing_image.image:
            return None

        image_url = listing_image.image.url
        request = self.context.get("request")
        if request is not None:
            return request.build_absolute_uri(image_url)
        return image_url

    def get_reply_to_text(self, obj):
        if not obj.reply_to_id:
            return None
        text = obj.reply_to.text.strip()
        if text:
            return text
        if obj.reply_to.attachment_type:
            return "Photo" if obj.reply_to.attachment_type == "photo" else "Video"
        return None

    def get_reply_to_sender(self, obj):
        return obj.reply_to.sender.username if obj.reply_to_id else None

    def get_is_mine(self, obj):
        request = self.context.get("request")
        return bool(request and request.user == obj.sender)

    def validate(self, attrs):
        if self.instance is not None:
            protected_relationships = ("conversation", "product", "reply_to")
            attempted_changes = [
                field
                for field in protected_relationships
                if field in self.initial_data
            ]
            if attempted_changes:
                raise serializers.ValidationError({
                    field: "This relationship cannot be changed after the message is created."
                    for field in attempted_changes
                })

        text = attrs.get("text", getattr(self.instance, "text", ""))
        attachment = attrs.get(
            "attachment",
            getattr(self.instance, "attachment", None),
        )
        attachment_type = attrs.get(
            "attachment_type",
            getattr(self.instance, "attachment_type", ""),
        )

        if not text.strip() and not attachment:
            raise serializers.ValidationError(
                "Write a message or attach a photo or video."
            )

        if attachment:
            if attachment.size > 50 * 1024 * 1024:
                raise serializers.ValidationError({
                    "attachment": "Attachments must be 50 MB or smaller."
                })

            extension = (
                attachment.name.rsplit(".", 1)[-1].lower()
                if "." in attachment.name
                else ""
            )

            if extension in MESSAGE_PHOTO_FORMATS:
                expected_type = "photo"
            elif extension in MESSAGE_VIDEO_EXTENSIONS:
                expected_type = "video"
            else:
                raise serializers.ValidationError({
                    "attachment": "Choose a supported photo or video file."
                })

            if attachment_type and attachment_type != expected_type:
                raise serializers.ValidationError({
                    "attachment_type": "The attachment type does not match the file."
                })

            if "attachment" in attrs:
                if expected_type == "photo":
                    validate_message_photo(attachment, extension)
                else:
                    validate_message_video(attachment, extension)

            attrs["attachment_type"] = expected_type
        else:
            attrs["attachment_type"] = ""

        return attrs
    class Meta:
        model = Message
        fields = [
            "id",
            "conversation",
            "product",
            "product_name",
            "product_image",
            "attachment",
            "attachment_upload",
            "attachment_type",
            "reply_to",
            "reply_to_text",
            "reply_to_sender",
            "sender",
            "is_mine",
            "text",
            "is_read",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "sender",
            "is_read",
            "created_at",
            "product_name",
            "product_image",
            "attachment",
            "reply_to_text",
            "reply_to_sender",
        ]




class BusinessFollowSerializer(serializers.ModelSerializer):
    user = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = BusinessFollow
        fields = [
            "id",
            "user",
            "business",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "user",
            "created_at",
        ]


class CommunitySerializer(serializers.ModelSerializer):
    is_following = serializers.SerializerMethodField()
    is_member = serializers.SerializerMethodField()
    is_owner = serializers.SerializerMethodField()
    latest_post = serializers.SerializerMethodField()

    class Meta:
        model = BusinessProfile
        fields = ["id", "name", "logo", "description", "is_following", "is_member", "is_owner", "latest_post"]

    def _user(self):
        return self.context["request"].user

    def get_is_following(self, obj):
        return BusinessFollow.objects.filter(user=self._user(), business=obj).exists()

    def get_is_member(self, obj):
        user = self._user()
        return obj.user_id == user.id or CommunityMembership.objects.filter(
            user=user, business=obj
        ).exists()

    def get_is_owner(self, obj):
        return obj.user_id == self._user().id

    def get_latest_post(self, obj):
        user = self._user()
        if obj.user_id != user.id and not CommunityMembership.objects.filter(
            user=user,
            business=obj,
        ).exists():
            return None
        post = obj.community_posts.first()
        if post is None:
            return None
        return CommunityPostSerializer(post, context=self.context).data


class CommunityPostSerializer(serializers.ModelSerializer):
    business_name = serializers.CharField(source="business.name", read_only=True)
    author = serializers.CharField(source="author.username", read_only=True)
    media = serializers.FileField(required=False, allow_null=True)

    class Meta:
        model = CommunityPost
        fields = [
            "id", "business", "business_name", "author", "message",
            "media", "media_type", "created_at",
        ]
        read_only_fields = ["id", "business_name", "author", "created_at"]

    def validate(self, attrs):
        message = attrs.get("message", getattr(self.instance, "message", ""))
        media = attrs.get("media", getattr(self.instance, "media", None))
        media_type = attrs.get("media_type", getattr(self.instance, "media_type", ""))
        if not str(message or "").strip() and not media:
            raise serializers.ValidationError("Add a message, photo, or video to your update.")
        if media:
            if media.size > 50 * 1024 * 1024:
                raise serializers.ValidationError({"media": "Media must be 50 MB or smaller."})
            extension = media.name.rsplit(".", 1)[-1].lower() if "." in media.name else ""
            image_extensions = {"jpg", "jpeg", "png", "gif", "webp"}
            video_extensions = {"mp4", "mov", "webm", "m4v"}
            expected_type = (
                "image" if extension in image_extensions
                else "video" if extension in video_extensions
                else None
            )
            if expected_type is None:
                raise serializers.ValidationError({"media": "Choose a supported image or video file."})
            if media_type and media_type != expected_type:
                raise serializers.ValidationError({"media_type": "The selected media type does not match the file."})
            attrs["media_type"] = expected_type
        else:
            attrs["media_type"] = ""
        return attrs

class NotificationSerializer(serializers.ModelSerializer):
    sender = serializers.StringRelatedField(read_only=True)

    class Meta:
        model = Notification
        fields = [
            "id",
            "sender",
            "conversation",
            "notification_type",
            "message",
            "is_read",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "sender",
            "conversation",
            "notification_type",
            "message",
            "created_at",
        ]

class SearchSerializer(serializers.Serializer):
    products = ProductSerializer(many=True)
    businesses = BusinessProfileSerializer(many=True)


class HomeFeedSerializer(serializers.Serializer):
    recommended = ProductSerializer(many=True)
    popular = ProductSerializer(many=True)
    new_arrivals = ProductSerializer(many=True)
    following = ProductSerializer(many=True)
    all_listings = ProductSerializer(many=True)

class RecentlyViewedSerializer(serializers.ModelSerializer):
    product = ProductSerializer(read_only=True)

    class Meta:
        model = ProductView
        fields = [
            "id",
            "product",
            "viewed_at",
        ]

class ReportSerializer(serializers.ModelSerializer):
    reporter = serializers.StringRelatedField(read_only=True)
    priority_changed_by = serializers.StringRelatedField(
        read_only=True,
        allow_null=True,
    )
    product_name = serializers.CharField(
        source="product.name",
        read_only=True,
        allow_null=True,
    )
    business_name = serializers.CharField(
        source="business.name",
        read_only=True,
        allow_null=True,
    )
    product_details = ProductSerializer(source="product", read_only=True)
    business_details = serializers.SerializerMethodField()

    class Meta:
        model = Report
        fields = [
            "id",
            "report_type",
            "product",
            "product_name",
            "product_details",
            "business",
            "business_name",
            "business_details",
            "reason",
            "reporter",
            "created_at",
            "priority",
            "priority_changed_at",
            "priority_changed_by",
            "review_status",
            "reviewed_at",
            "reviewed_by",
        ]

        read_only_fields = [
            "id",
            "created_at",
            "priority",
            "priority_changed_at",
            "priority_changed_by",
            "review_status",
            "reviewed_at",
            "reviewed_by",
        ]

    def get_business_details(self, obj):
        business = obj.business
        if business is None and obj.product_id:
            business = obj.product.business
        if business is None:
            return None

        logo = business.logo.url if business.logo else None
        request = self.context.get("request")
        if logo and request is not None:
            logo = request.build_absolute_uri(logo)

        return {
            "id": business.id,
            "name": business.name,
            "description": business.description,
            "logo": logo,
            "owner": business.user.username,
            "school": business.school.name,
            "is_suspended": business.is_suspended,
        }

    def validate(self, attrs):
        report_type = attrs.get(
            "report_type",
            getattr(self.instance, "report_type", None),
        )
        product = attrs.get("product", getattr(self.instance, "product", None))
        business = attrs.get("business", getattr(self.instance, "business", None))

        if report_type == Report.PRODUCT:
            if product is None:
                raise serializers.ValidationError(
                    {"product": "Choose the product you are reporting."}
                )
            if business is not None:
                raise serializers.ValidationError(
                    {"business": "A product report cannot include a business."}
                )
        elif report_type == Report.BUSINESS:
            if business is None:
                raise serializers.ValidationError(
                    {"business": "Choose the business you are reporting."}
                )
            if product is not None:
                raise serializers.ValidationError(
                    {"product": "A business report cannot include a product."}
                )
        else:
            raise serializers.ValidationError(
                {"report_type": "Choose product or business."}
            )

        reason = attrs.get("reason", getattr(self.instance, "reason", ""))
        if not reason.strip():
            raise serializers.ValidationError(
                {"reason": "Explain why you are reporting this."}
            )

        # Prevent the same user from having multiple pending
        # reports for the same product or business.
        request = self.context.get("request")
        if (
            self.instance is None
            and request is not None
            and request.user.is_authenticated
        ):
            existing_reports = Report.objects.filter(
                reporter=request.user,
                review_status=Report.PENDING,
            )
            if report_type == Report.PRODUCT:
                if existing_reports.filter(product=product).exists():
                    raise serializers.ValidationError({
                        "product": "You already have a pending report for this product."
                    })
            elif report_type == Report.BUSINESS:
                if existing_reports.filter(business=business).exists():
                    raise serializers.ValidationError({
                        "business": "You already have a pending report for this business."
                    })

        return attrs


class AdminProfileManagementSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source="user.username")
    email = serializers.EmailField(source="user.email", required=False, allow_blank=True)
    first_name = serializers.CharField(source="user.first_name", required=False, allow_blank=True)
    last_name = serializers.CharField(source="user.last_name", required=False, allow_blank=True)
    password = serializers.CharField(write_only=True, required=False, trim_whitespace=False)
    school_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        write_only=True,
        required=False,
    )
    school_names = serializers.SerializerMethodField()
    created_by_username = serializers.SerializerMethodField()

    class Meta:
        model = AdminProfile
        fields = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "password",
            "role",
            "is_active",
            "school_ids",
            "school_names",
            "created_by_username",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "school_names",
            "created_by_username",
            "created_at",
            "updated_at",
        ]

    def get_school_names(self, obj):
        return list(obj.schools.order_by("name").values_list("name", flat=True))

    def get_created_by_username(self, obj):
        return obj.created_by.username if obj.created_by else None

    def to_internal_value(self, data):
        if isinstance(data, dict):
            forbidden_fields = {
                field: "This field is not permitted."
                for field in ("is_superuser", "is_staff")
                if field in data
            }
            if forbidden_fields:
                raise serializers.ValidationError(forbidden_fields)

        return super().to_internal_value(data)

    def validate(self, attrs):
        user_data = attrs.get("user", {})
        username = user_data.get("username")
        email = user_data.get("email")

        if username:
            users = User.objects.filter(username__iexact=username)
            if self.instance:
                users = users.exclude(pk=self.instance.user_id)
            if users.exists():
                raise serializers.ValidationError({
                    "username": "This username is already in use."
                })

        if email:
            users = User.objects.filter(email__iexact=email)
            if self.instance:
                users = users.exclude(pk=self.instance.user_id)
            if users.exists():
                raise serializers.ValidationError({
                    "email": "This email address is already in use."
                })

        school_ids = attrs.get("school_ids")
        if school_ids is None:
            school_ids = (
                list(self.instance.schools.values_list("id", flat=True))
                if self.instance else []
            )

        if len(school_ids) != len(set(school_ids)):
            raise serializers.ValidationError({
                "school_ids": "A school cannot be assigned more than once."
            })

        schools = School.objects.filter(id__in=school_ids)
        if schools.count() != len(school_ids):
            raise serializers.ValidationError({
                "school_ids": "One or more selected schools do not exist."
            })

        role = attrs.get(
            "role",
            self.instance.role if self.instance else None,
        )

        if (
            role == AdminProfile.SUPER_ADMIN
            and (
                self.instance is None
                or self.instance.role != AdminProfile.SUPER_ADMIN
            )
        ):
            raise serializers.ValidationError({
                "role": (
                    "A Super Admin can only be provisioned through the "
                    "controlled initial setup process."
                )
            })

        requested_active = attrs.get(
            "is_active",
            self.instance.is_active if self.instance else True,
        )

        if (
            self.instance is not None
            and requested_active
            and not self.instance.is_active
            and not self.instance.user.is_active
        ):
            raise serializers.ValidationError({
                "is_active": (
                    "Reactivate the underlying user account separately "
                    "before restoring administrator privileges."
                )
            })

        if (
            self.instance is not None
            and self.instance.role == AdminProfile.SUPER_ADMIN
            and requested_active
            and not self.instance.is_active
            and AdminProfile.objects.filter(
                role=AdminProfile.SUPER_ADMIN,
                is_active=True,
            ).exclude(pk=self.instance.pk).exists()
        ):
            raise serializers.ValidationError({
                "is_active": (
                    "Another active Super Admin already exists. "
                    "Deactivate that account before reactivating this one."
                )
            })

        if role == AdminProfile.SCHOOL_ADMIN and not school_ids:
            raise serializers.ValidationError({
                "school_ids": "A School Admin must be assigned at least one school."
            })

        if role == AdminProfile.SUPER_ADMIN and school_ids:
            raise serializers.ValidationError({
                "school_ids": "A Super Admin must not have school restrictions."
            })

        password = attrs.get("password")
        if not self.instance and not password:
            raise serializers.ValidationError({
                "password": "A password is required when creating an administrator."
            })

        if password:
            try:
                validate_password(password)
            except DjangoValidationError as exc:
                raise serializers.ValidationError({
                    "password": list(exc.messages)
                })

        return attrs

    @transaction.atomic
    def create(self, validated_data):
        user_data = validated_data.pop("user", {})
        password = validated_data.pop("password")
        school_ids = validated_data.pop("school_ids", [])

        request = self.context.get("request")

        user = User.objects.create_user(
            username=user_data["username"],
            email=user_data.get("email", ""),
            password=password,
            first_name=user_data.get("first_name", ""),
            last_name=user_data.get("last_name", ""),
            is_staff=True,
            is_superuser=False,
            is_active=True,
        )

        profile = AdminProfile.objects.create(
            user=user,
            created_by=request.user if request else None,
            **validated_data,
        )

        AdminSchoolAssignment.objects.bulk_create([
            AdminSchoolAssignment(
                admin_profile=profile,
                school_id=school_id,
                assigned_by=request.user if request else None,
            )
            for school_id in school_ids
        ])

        return profile

    @transaction.atomic
    def update(self, instance, validated_data):
        user_data = validated_data.pop("user", {})
        password = validated_data.pop("password", None)
        school_ids = validated_data.pop("school_ids", None)

        user = instance.user

        for field in ("username", "email", "first_name", "last_name"):
            if field in user_data:
                setattr(user, field, user_data[field])

        if password:
            user.set_password(password)

        for field, value in validated_data.items():
            setattr(instance, field, value)

        user.is_staff = True
        user.is_superuser = False

        user.save()
        instance.save()

        if school_ids is not None:
            AdminSchoolAssignment.objects.filter(
                admin_profile=instance
            ).delete()

            request = self.context.get("request")
            AdminSchoolAssignment.objects.bulk_create([
                AdminSchoolAssignment(
                    admin_profile=instance,
                    school_id=school_id,
                    assigned_by=request.user if request else None,
                )
                for school_id in school_ids
            ])

        return instance

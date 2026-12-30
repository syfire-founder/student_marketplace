import logging
import mimetypes
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, connection, transaction
from django.db.models import Avg, Count, Q
from django.db.models.functions import TruncDate
from django.http import FileResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone

from rest_framework import generics, status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.filters import SearchFilter
from rest_framework.generics import ListAPIView
from rest_framework.permissions import (
    AllowAny,
    IsAuthenticated,
    IsAuthenticatedOrReadOnly,
)
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet


from .models import (
    AccountRecoveryCode,
    AdminProfile,
    AppVisit,
    BusinessFollow,
    BusinessProfile,
    BusinessProfileVisit,
    BusinessSuspension,
    CampusLocation,
    Category,
    CommunityMembership,
    CommunityPost,
    Conversation,
    ConversationPair,
    ListingImage,
    Message,
    Notification,
    PendingRegistration,
    Product,
    ProductFavorite,
    ProductView,
    Report,
    Review,
    School,
    UserProfile,
)
from .pagination import MarketplacePagination
from .permissions import (
    IsBluuBaseAdmin,
    IsBluuBaseSuperAdmin,
    IsBusinessOwner,
    IsOwnerOrReadOnly,
    IsReviewOwner,
    get_active_admin_profile,
)
from .serializers import (
    AdminProfileManagementSerializer,
    BusinessDashboardSerializer,
    BusinessFollowSerializer,
    BusinessProfileSerializer,
    CampusLocationSerializer,
    CategorySerializer,
    CommunityPostSerializer,
    CommunitySerializer,
    ConversationSerializer,
    HomeFeedSerializer,
    MessageSerializer,
    ListingImageSerializer,
    NotificationSerializer,
    ProductFavoriteSerializer,
    ProductSerializer,
    RecentlyViewedSerializer,
    ReportSerializer,
    ReviewSerializer,
    SchoolSerializer,
    SearchSerializer,
    UserProfileSerializer,
    UserRegisterSerializer,
)
from .utils import create_notification


logger = logging.getLogger(__name__)


def _create_email_code():
    return f"{secrets.randbelow(1_000_000):06d}"


def _send_short_email(to_email, subject, message):
    if not settings.EMAIL_NOTIFICATIONS_ENABLED:
        return True
    if not to_email:
        return False
    try:
        send_mail(
            subject,
            message,
            settings.DEFAULT_FROM_EMAIL,
            [to_email],
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception("Could not send an application email to %s", to_email)
        return False


def _get_or_create_direct_conversation(first_user, second_user):
    if first_user.id == second_user.id:
        return None

    user_low_id, user_high_id = sorted([first_user.id, second_user.id])
    pair = ConversationPair.objects.filter(
        user_low_id=user_low_id,
        user_high_id=user_high_id,
    ).select_related("conversation").first()
    if pair is not None:
        return pair.conversation

    conversation = Conversation.objects.create()
    conversation.participants.add(first_user, second_user)
    try:
        with transaction.atomic():
            pair = ConversationPair.objects.create(
                user_low_id=user_low_id,
                user_high_id=user_high_id,
                conversation=conversation,
            )
    except IntegrityError:
        conversation.delete()
        pair = ConversationPair.objects.select_related("conversation").get(
            user_low_id=user_low_id,
            user_high_id=user_high_id,
        )
    return pair.conversation


def _send_inbox_message(sender, recipient, text):
    try:
        with transaction.atomic():
            conversation = _get_or_create_direct_conversation(
                sender,
                recipient,
            )
            if conversation is None:
                return False

            Message.objects.create(
                conversation=conversation,
                sender=sender,
                text=text,
            )
            create_notification(
                recipient=recipient,
                sender=sender,
                notification_type=Notification.MESSAGE,
                message="You received a message from the BluuBase team.",
                conversation=conversation,
            )
        return True
    except Exception:
        logger.exception(
            "Could not create an inbox message from user %s to user %s",
            sender.pk,
            recipient.pk,
        )
        return False

# import here
class UserProfileView(generics.RetrieveUpdateAPIView):
    serializer_class = UserProfileSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user.userprofile

    def perform_update(self, serializer):
        profile = serializer.instance
        selected_school = serializer.validated_data.get("school", profile.school)
        if profile.school_id is not None and (
            selected_school is None or selected_school.pk != profile.school_id
        ):
            raise PermissionDenied(
                "Your school cannot be changed after setup. Contact support if this is incorrect."
            )
        if selected_school is None:
            raise ValidationError({"school": "Choose your school to continue."})
        serializer.save()


def _school_scoped_queryset(queryset, user, school_field):
    """Keep marketplace data within the signed-in user's selected school."""
    if not user.is_authenticated:
        return queryset.none()
    try:
        school = user.userprofile.school
    except UserProfile.DoesNotExist:
        return queryset.none()
    if school is None:
        return queryset.none()
    return queryset.filter(**{school_field: school})



class BusinessProfileViewSet(viewsets.ModelViewSet):
    serializer_class = BusinessProfileSerializer
    pagination_class = MarketplacePagination
    filter_backends = [SearchFilter]
    search_fields = ["name", "description"]
    ordering_fields = ["name", "id"]
    ordering = ["-id"]

    def get_queryset(self):
        queryset = BusinessProfile.objects.select_related(
            "school", "campus_location", "user", "category"
        )
        user = self.request.user
        if not user.is_authenticated:
            return queryset.none()
        try:
            school = user.userprofile.school
        except UserProfile.DoesNotExist:
            return queryset.none()
        if school is None:
            return queryset.none()
        return queryset.filter(
            Q(is_suspended=False, school=school) | Q(user=user, school=school)
        ).order_by("-id")

    @action(
        detail=False,
        methods=["get"],
        url_path="mine",
        permission_classes=[IsAuthenticated],
    )
    def mine(self, request):
        business = self.get_queryset().filter(user=request.user).first()
        if business is None:
            return Response(
                {"detail": "You do not have a business profile yet."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(self.get_serializer(business).data)

    def get_permissions(self):
        if getattr(self, "action", None) == "mine":
            return [IsAuthenticated()]

        if self.request.method in ["GET", "HEAD", "OPTIONS"]:
            return [AllowAny()]

        if self.request.method == "POST":
            return [IsAuthenticated()]

        return [IsAuthenticated(), IsBusinessOwner()]

    def perform_create(self, serializer):
        if BusinessProfile.objects.filter(user=self.request.user).exists():
            raise ValidationError(
                "You already have a business profile."
            )

        try:
            profile = self.request.user.userprofile
        except UserProfile.DoesNotExist:
            raise ValidationError(
                "Please complete your profile before creating a business profile."
            )

        if profile.school is None:
            raise ValidationError(
                "Please select your school before creating a business profile."
            )

        business = serializer.save(
            user=self.request.user,
            school=profile.school
        )
        _send_short_email(
            self.request.user.email,
            "Your BluuBase business profile is ready",
            f'Hi {self.request.user.username}, your business profile "{business.name}" '
            "has been created. You can now add products or services for students to find.",
        )

    def retrieve(self, request, *args, **kwargs):
        business = self.get_object()
        if request.user.is_authenticated:
            BusinessProfileVisit.objects.update_or_create(
                user=request.user,
                business=business,
                defaults={"viewed_at": timezone.now()},
            )
        return Response(self.get_serializer(business).data)

class BusinessProfileSearchViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Allows searching other users' business profiles.
    Users cannot edit/delete others' profiles here
    """
    serializer_class = BusinessProfileSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [SearchFilter]
    search_fields = ['name', 'description']
    ordering_fields = ['name', 'id']

    def get_queryset(self):
        queryset = BusinessProfile.objects.filter(
            is_suspended=False
        ).select_related("school", "campus_location", "user", "category")
        return _school_scoped_queryset(queryset, self.request.user, "school")
    ordering = ["-id"]


class CategoryListView(ListAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

class CategoryListCreateView(generics.ListCreateAPIView):
    queryset = Category.objects.all().order_by("id")
    serializer_class = CategorySerializer

    def get_permissions(self):
        if self.request.method in ["GET", "HEAD", "OPTIONS"]:
            return [AllowAny()]
        return [IsBluuBaseSuperAdmin()]


class CategoryRetrieveUpdateDestroyView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer

    def get_permissions(self):
        if self.request.method in ["GET", "HEAD", "OPTIONS"]:
            return [AllowAny()]
        return [IsBluuBaseSuperAdmin()]


class RegisterView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = UserRegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        username = serializer.validated_data["username"].strip()
        email = serializer.validated_data["email"].strip().lower()
        password = serializer.validated_data["password"]
        school = serializer.validated_data.get("school")

        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError({"email": "An account already uses this email."})
        try:
            validate_password(password, user=User(username=username, email=email))
        except DjangoValidationError as error:
            raise ValidationError({"password": error.messages})

        if not settings.REQUIRE_EMAIL_VERIFICATION:
            with transaction.atomic():
                serializer.validated_data["username"] = username
                serializer.validated_data["email"] = email
                user = serializer.save()
                token, _ = Token.objects.get_or_create(user=user)
            return Response(
                {"token": token.key, "is_admin": False},
                status=status.HTTP_201_CREATED,
            )

        if not settings.EMAIL_NOTIFICATIONS_ENABLED:
            return Response(
                {"detail": "Email verification is not available right now."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        now = timezone.now()
        PendingRegistration.objects.filter(expires_at__lte=now).delete()
        pending = PendingRegistration.objects.filter(email__iexact=email).first()
        if pending is None:
            pending = PendingRegistration.objects.filter(username__iexact=username).first()
        if pending is not None:
            email_conflict = PendingRegistration.objects.filter(
                email__iexact=email
            ).exclude(pk=pending.pk).exists()
            if email_conflict:
                raise ValidationError({"email": "A registration is already pending for this email."})
            if (now - pending.last_sent_at).total_seconds() < 60:
                return Response(
                    {"detail": "A code was sent recently. Please check your email or wait before requesting another."},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )
        elif PendingRegistration.objects.filter(username__iexact=username).exists():
            raise ValidationError({"username": "A registration is already pending for this username."})

        code = _create_email_code()
        if pending is None:
            pending = PendingRegistration.objects.create(
                username=username,
                email=email,
                password_hash=make_password(password),
                school=school,
                code_hash=make_password(code),
                expires_at=now + timedelta(minutes=10),
                last_sent_at=now - timedelta(minutes=2),
            )
        else:
            pending.username = username
            pending.email = email
            pending.password_hash = make_password(password)
            pending.school = school
            pending.code_hash = make_password(code)
            pending.expires_at = now + timedelta(minutes=10)
            pending.attempts = 0
            pending.last_sent_at = now - timedelta(minutes=2)
            pending.save(update_fields=[
                "password_hash", "school", "code_hash", "expires_at",
                "attempts", "last_sent_at", "username", "email",
            ])

        sent = _send_short_email(
            email,
            "Your BluuBase registration code",
            f"Your BluuBase registration code is {code}. It expires in 10 minutes. "
            "If you did not request this, you can ignore this email.",
        )
        if not sent:
            return Response(
                {"detail": "We could not send your code right now. Please try again shortly."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        pending.last_sent_at = now
        pending.save(update_fields=["last_sent_at"])
        return Response(
            {"detail": "A registration code was sent to your email.", "expires_in_seconds": 600},
            status=status.HTTP_202_ACCEPTED,
        )


class VerifyRegistrationView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if not settings.REQUIRE_EMAIL_VERIFICATION:
            return Response(
                {"detail": "Email verification is disabled for this test release."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        email = str(request.data.get("email", "")).strip().lower()
        code = str(request.data.get("code", "")).strip()
        if not email or not code:
            raise ValidationError({"detail": "Enter the email address and code."})

        with transaction.atomic():
            pending = PendingRegistration.objects.select_for_update().filter(
                email__iexact=email
            ).first()
            if pending is None:
                return Response({"detail": "The code is invalid or expired."}, status=400)
            if pending.expires_at <= timezone.now():
                pending.delete()
                return Response({"detail": "The code expired. Start registration again."}, status=400)
            if pending.attempts >= 5:
                pending.delete()
                return Response({"detail": "Too many incorrect attempts. Start registration again."}, status=400)
            if not check_password(code, pending.code_hash):
                pending.attempts += 1
                pending.save(update_fields=["attempts"])
                return Response({"detail": "The code is incorrect."}, status=400)

            user = User(
                username=pending.username,
                email=pending.email,
                password=pending.password_hash,
            )
            user.save(force_insert=True)
            UserProfile.objects.create(user=user, school=pending.school)
            token, _ = Token.objects.get_or_create(user=user)
            pending.delete()

        _send_short_email(
            user.email,
            "Welcome to BluuBase",
            f"Hi {user.username}, your BluuBase account is ready. Open the app and "
            "choose your school to finish setup and explore campus listings.",
        )
        return Response(
            {"token": token.key, "is_admin": False},
            status=status.HTTP_201_CREATED,
        )


class ResendRegistrationCodeView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if not settings.REQUIRE_EMAIL_VERIFICATION:
            return Response(
                {"detail": "Email verification is disabled for this test release."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        email = str(request.data.get("email", "")).strip().lower()
        pending = PendingRegistration.objects.filter(email__iexact=email).first()
        if pending is None:
            return Response({"detail": "No pending registration was found."}, status=404)
        now = timezone.now()
        if (now - pending.last_sent_at).total_seconds() < 60:
            return Response(
                {"detail": "Please wait before requesting another code."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        code = _create_email_code()
        pending.code_hash = make_password(code)
        pending.expires_at = now + timedelta(minutes=10)
        pending.attempts = 0
        pending.save(update_fields=["code_hash", "expires_at", "attempts"])
        if not _send_short_email(
            email,
            "Your new BluuBase registration code",
            f"Your new BluuBase registration code is {code}. It expires in 10 minutes.",
        ):
            return Response(
                {"detail": "We could not send your code right now. Please try again shortly."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        pending.last_sent_at = now
        pending.save(update_fields=["last_sent_at"])
        return Response({"detail": "A new code was sent to your email."})



def _can_use_password_recovery(user):
    """
    Allow active regular users and active BluuBase administrators
    to recover their accounts.

    Django staff status alone does not determine BluuBase admin access.
    """
    if not user.is_active:
        return False

    try:
        user.admin_profile
    except AdminProfile.DoesNotExist:
        return not user.is_staff and not user.is_superuser

    # An inactive or invalid AdminProfile removes admin privileges,
    # but does not remove the active User account's recovery eligibility.
    return True


class PasswordResetRequestView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        if not settings.EMAIL_NOTIFICATIONS_ENABLED:
            return Response(
                {"detail": "Password recovery by email is paused during testing."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        email = str(request.data.get("email", "")).strip().lower()

        user = User.objects.filter(
            email__iexact=email,
            is_active=True,
        ).first()

        if user is not None and _can_use_password_recovery(user):
            now = timezone.now()

            recovery, _ = AccountRecoveryCode.objects.get_or_create(
                user=user,
                defaults={
                    "code_hash": make_password(_create_email_code()),
                    "expires_at": now,
                    "last_sent_at": now - timedelta(minutes=2),
                },
            )

            if (now - recovery.last_sent_at).total_seconds() >= 60:
                code = _create_email_code()
                recovery.code_hash = make_password(code)
                recovery.expires_at = now + timedelta(minutes=10)
                recovery.attempts = 0
                recovery.save(
                    update_fields=["code_hash", "expires_at", "attempts"]
                )

                if _send_short_email(
                    user.email,
                    "Reset your BluuBase password",
                    f"Your BluuBase password reset code is {code}. "
                    "It expires in 10 minutes. "
                    "If you did not request this, ignore this email.",
                ):
                    recovery.last_sent_at = now
                    recovery.save(update_fields=["last_sent_at"])

        return Response({
            "detail": (
                "If an account uses that email, a password reset code "
                "will be sent shortly."
            )
        })


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()
        code = str(request.data.get("code", "")).strip()
        new_password = str(request.data.get("new_password", ""))

        recovery = AccountRecoveryCode.objects.select_related("user").filter(
            user__email__iexact=email,
            user__is_active=True,
        ).first()

        if (
            recovery is None
            or not code
            or not new_password
            or not _can_use_password_recovery(recovery.user)
        ):
            return Response(
                {"detail": "The code is invalid or expired."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if recovery.expires_at <= timezone.now() or recovery.attempts >= 5:
            recovery.delete()
            return Response(
                {"detail": "The code is invalid or expired."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not check_password(code, recovery.code_hash):
            recovery.attempts += 1
            recovery.save(update_fields=["attempts"])
            return Response(
                {"detail": "The code is incorrect."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            validate_password(new_password, user=recovery.user)
        except DjangoValidationError as error:
            raise ValidationError({"new_password": error.messages})

        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=recovery.user_id)

            # Recheck account eligibility before changing the password.
            if not _can_use_password_recovery(user):
                return Response(
                    {"detail": "The code is invalid or expired."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            user.set_password(new_password)
            user.save(update_fields=["password"])

            Token.objects.filter(user=user).delete()
            recovery.delete()

        return Response({
            "detail": (
                "Your password was reset. Please sign in with your new password."
            )
        })




class RegularLoginView(APIView):
    """
    Shared sign-in for every BluuBase account.

    Only an active AdminProfile grants BluuBase administrator access.
    Django staff/superuser flags and business profiles do not determine
    the account type.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        user = authenticate(
            request,
            username=request.data.get("username"),
            password=request.data.get("password"),
        )
        if user is None:
            return Response(
                {"detail": "Incorrect username or password."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            admin_profile = user.admin_profile
        except AdminProfile.DoesNotExist:
            admin_profile = None

        is_admin = (
            admin_profile is not None
            and admin_profile.is_active
            and admin_profile.role in {
                AdminProfile.SUPER_ADMIN,
                AdminProfile.SCHOOL_ADMIN,
            }
        )

        token, _ = Token.objects.get_or_create(user=user)
        response_data = {
            "token": token.key,
            "is_admin": is_admin,
        }

        if is_admin:
            response_data["role"] = admin_profile.role

        return Response(response_data)


class AdminLoginView(RegularLoginView):
    """
    Backward-compatible alias. Both login URLs use identical account
    classification; new clients should use /auth/login/.
    """
    pass


class SessionView(APIView):
    """
    Return the account type associated with the authenticated token.
    AdminProfile is authoritative; client-side role data is not trusted.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            admin_profile = request.user.admin_profile
        except AdminProfile.DoesNotExist:
            admin_profile = None

        if admin_profile is None:
            return Response({"is_admin": False})

        if (
            not admin_profile.is_active
            or admin_profile.role not in {
                AdminProfile.SUPER_ADMIN,
                AdminProfile.SCHOOL_ADMIN,
            }
        ):
            return Response({"is_admin": False})

        return Response({
            "is_admin": True,
            "role": admin_profile.role,
        })


class ProductViewSet(viewsets.ModelViewSet):

    serializer_class = ProductSerializer
    permission_classes = [
        IsAuthenticatedOrReadOnly,
        IsOwnerOrReadOnly,
    ]
    pagination_class = MarketplacePagination

    def get_queryset(self):
        user = self.request.user

        queryset = Product.objects.select_related(
            "business",
            "business__school",
            "business__user",
            "business__campus_location",
        ).prefetch_related(
            "images"
        )

        if not user.is_authenticated:
            return queryset.none()

        try:
            user_school = user.userprofile.school
        except UserProfile.DoesNotExist:
            return queryset.none()

        if user_school is None:
            return queryset.none()

        filtered = queryset.filter(
            Q(
                is_private=False,
                business__school=user_school,
                business__is_suspended=False,
            )
            |
            Q(
                business__user=user,
                business__school=user_school,
            )
        ).distinct()

        return filtered

    def _get_business_for_write(self):
        try:
            business = self.request.user.businessprofile
        except BusinessProfile.DoesNotExist:
            raise PermissionDenied(
                "You do not have a business profile."
            )

        if business.is_suspended:
            raise PermissionDenied(
                "Your business profile is suspended, so you cannot add listings."
            )
        return business

    def create(self, request, *args, **kwargs):
        # Reject non-owners before serializer validation can reveal listing fields.
        self._get_business_for_write()
        return super().create(request, *args, **kwargs)


    def perform_create(self, serializer):
        business = self._get_business_for_write()

        images = self.request.FILES.getlist("images")
        if not images:
            raise ValidationError({"images": "Add at least one listing photo."})
        if len(images) > 5:
            raise ValidationError({"images": "A listing can have up to 5 photos."})
        if any(image.size > 2 * 1024 * 1024 for image in images):
            raise ValidationError({"images": "Each photo must be under 2 MB."})

        created_files = []

        try:
            with transaction.atomic():
                product = serializer.save(business=business)

                for image in images:
                    listing_image = ListingImage.objects.create(
                        product=product,
                        image=image,
                    )

                    created_files.append(
                        (
                            listing_image.image.storage,
                            listing_image.image.name,
                        )
                    )

        except Exception:
            # The atomic block has rolled back before we reach this point.
            # Remove files created during this operation if no database
            # record references them.
            for storage, image_name in created_files:
                try:
                    still_referenced = ListingImage.objects.filter(
                        image=image_name
                    ).exists()

                    if not still_referenced:
                        storage.delete(image_name)

                except Exception:
                    # Do not hide the original upload/database exception.
                    pass

            raise

    def retrieve(self, request, *args, **kwargs):
        product = self.get_object()

        ProductView.objects.create(
            product=product,
            user=request.user if request.user.is_authenticated else None
        )

        serializer = self.get_serializer(product)

        return Response(serializer.data)

    def get_permissions(self):

        if self.action == "favorite":
            return [IsAuthenticated()]

        return super().get_permissions()

    @action(
        detail=True,
        methods=["get", "post", "delete"],
        url_path="favorite"
    )
    def favorite(self, request, pk=None):
        product = self.get_object()

        if request.method == "GET":
            is_favorite = ProductFavorite.objects.filter(
                user=request.user,
                product=product
            ).exists()

            return Response({
                "is_favorite": is_favorite
            })

        if request.method == "POST":
            favorite, created = ProductFavorite.objects.get_or_create(
                user=request.user,
                product=product
            )

            if not created:
                return Response(
                    {
                        "detail":
                        "You have already favorited this product."
                    },
                    status=400
                )

            return Response(
                {
                    "id": favorite.id,
                    "product": product.id,
                    "detail": "Product added to favorites."
                },
                status=201
            )

        deleted, _ = ProductFavorite.objects.filter(
            user=request.user,
            product=product
        ).delete()

        if deleted == 0:
            return Response(
                {
                    "detail": "Product is not in your favorites."
                },
                status=404
            )

        return Response(
            {"detail": "Product removed from favorites."},
            status=204
        )


class ListingImageViewSet(viewsets.ModelViewSet):

    serializer_class = ListingImageSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return ListingImage.objects.filter(product__business__user=self.request.user)

    def _cleanup_failed_upload(self, instance, original_image_name=None):
        if instance is None:
            return

        image = getattr(instance, "image", None)
        if not image or not image.name:
            return

        image_name = image.name
        if image_name == original_image_name:
            return

        try:
            using = instance._state.db or "default"
            still_referenced = ListingImage.objects.using(using).filter(
                image=image_name
            ).exists()

            if not still_referenced:
                image.storage.delete(image_name)
        except Exception:
            logger.exception(
                "Failed to clean up listing image after an API operation failed."
            )

    def perform_create(self, serializer):
        product_id = self.request.data.get("product")

        if not product_id:
            raise ValidationError("Product is required.")

        product = get_object_or_404(Product, id=product_id)

        if product.business.user != self.request.user:
            raise PermissionDenied(
                "You cannot upload images to this listing."
            )

        if product.images.count() >= 5:
            raise ValidationError("Maximum 5 images allowed.")

        try:
            with transaction.atomic():
                serializer.save(product=product)
        except Exception:
            self._cleanup_failed_upload(getattr(serializer, "instance", None))
            raise

    def perform_update(self, serializer):
        original_instance = serializer.instance
        original_image_name = (
            original_instance.image.name if original_instance.image else None
        )

        try:
            with transaction.atomic():
                serializer.save()
        except Exception:
            self._cleanup_failed_upload(
                serializer.instance,
                original_image_name=original_image_name,
            )
            raise



class SchoolViewSet(ModelViewSet):
    queryset = School.objects.all().order_by("name")
    serializer_class = SchoolSerializer

    def get_permissions(self):
        if self.request.method in ["GET", "HEAD", "OPTIONS"]:
            return [AllowAny()]
        return [IsBluuBaseSuperAdmin()]


class CampusLocationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = CampusLocationSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        queryset = CampusLocation.objects.select_related("school").order_by("name")
        return _school_scoped_queryset(queryset, self.request.user, "school")



class ReviewViewSet(viewsets.ModelViewSet):
    serializer_class = ReviewSerializer
    queryset = Review.objects.select_related(
        "user",
        "business"
    )
    pagination_class = MarketplacePagination

    def get_queryset(self):
        queryset = self.queryset.filter(business__is_suspended=False)
        queryset = _school_scoped_queryset(
            queryset, self.request.user, "business__school"
        )
        business_id = self.request.query_params.get("business")
        if business_id:
            try:
                business_id = int(business_id)
            except (TypeError, ValueError):
                return queryset.none()
            queryset = queryset.filter(business_id=business_id)
        return queryset

    def get_permissions(self):
        if self.request.method in ["GET", "HEAD", "OPTIONS"]:
            return [AllowAny()]

        if self.request.method == "POST":
            return [IsAuthenticated()]

        return [IsAuthenticated(), IsReviewOwner()]

    def perform_create(self, serializer):
        business = serializer.validated_data.get("business")
        if business is None or not _school_scoped_queryset(
            BusinessProfile.objects.filter(pk=business.pk),
            self.request.user,
            "school",
        ).exists():
            raise PermissionDenied("This business is not available at your school.")
        serializer.save(user=self.request.user)


class BusinessDashboardView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            business = request.user.businessprofile
        except BusinessProfile.DoesNotExist:
            raise ValidationError(
                "You do not have a business profile."
            )

        top_products = (
            business.products
            .annotate(view_count=Count("views"))
            .order_by("-view_count", "-created_at")[:5]
        )

        last_week = timezone.now() - timedelta(days=7)

        trending_products = (
            business.products
            .annotate(
                views_last_7_days=Count(
                    "views",
                    filter=Q(
                        views__viewed_at__gte=last_week
                        )
                    )
                )
                .order_by("-views_last_7_days")[:5]
            )

        recent_reviews = (
            Review.objects
            .filter(business=business)
            .select_related("user")
            .order_by("-created_at")[:5]
        )

        data = {
            "business": business.name,
            "followers": business.followers.count(),
            "products": business.products.count(),
            "reviews": Review.objects.filter(
                business=business
            ).count(),
            "average_rating": (
                Review.objects.filter(
                    business=business
                ).aggregate(
                    Avg("rating")
                )["rating__avg"] or 0
            ),
            "favorites": ProductFavorite.objects.filter(
                product__business=business
            ).count(),
            "total_views": ProductView.objects.filter(
                product__business=business
            ).count(),
            "top_products": [
                {
                    "id": product.id,
                    "name": product.name,
                    "views": product.view_count,
                }
                for product in top_products
            ],
            "trending_products": [
                {
                    "id": product.id,
                    "name": product.name,
                    "views_last_7_days": product.views_last_7_days,
                    }
                    for product in trending_products
                ],
            "recent_reviews": [
                {
                    "user": review.user.username,
                    "rating": review.rating,
                    "comment": review.comment,
                    "created_at": review.created_at,
                }
                for review in recent_reviews
                ],
        }

        serializer = BusinessDashboardSerializer(instance=data)

        return Response(serializer.data)


class ConversationViewSet(viewsets.ModelViewSet):
    serializer_class = ConversationSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = MarketplacePagination

    def get_queryset(self):
        return (
            Conversation.objects
            .filter(participants=self.request.user)
            .prefetch_related("participants")
            .order_by("-updated_at")
        )

    @action(detail=False, methods=["get"], url_path="unread-count")
    def unread_count(self, request):
        count = Message.objects.filter(
            conversation__participants=request.user,
            is_read=False,
        ).exclude(sender=request.user).count()
        return Response({"unread_count": count})




    def create(self, request, *args, **kwargs):
        participant_ids = request.data.get("participants", [])

        if not isinstance(participant_ids, list) or len(participant_ids) != 1:
            raise ValidationError(
                "Provide exactly one user to start a conversation."
            )

        other_user = get_object_or_404(
            User,
            id=participant_ids[0]
        )

        if other_user == request.user:
            raise ValidationError(
                "You cannot start a conversation with yourself."
            )

        user_low_id, user_high_id = sorted(
            [request.user.id, other_user.id]
        )

        with transaction.atomic():
            pair = ConversationPair.objects.filter(
                user_low_id=user_low_id,
                user_high_id=user_high_id,
            ).select_related("conversation").first()

            if pair:
                serializer = self.get_serializer(pair.conversation)
                return Response(serializer.data)

            conversation = Conversation.objects.create()
            conversation.participants.add(request.user, other_user)

            try:
                # Keep the unique-constraint failure inside a savepoint so
                # the surrounding transaction remains usable for recovery.
                with transaction.atomic():
                    ConversationPair.objects.create(
                        user_low_id=user_low_id,
                        user_high_id=user_high_id,
                        conversation=conversation,
                    )
            except IntegrityError:
                # Another request may have created this pair concurrently.
                conversation.delete()

                pair = ConversationPair.objects.select_related(
                    "conversation"
                ).get(
                    user_low_id=user_low_id,
                    user_high_id=user_high_id,
                )

                serializer = self.get_serializer(pair.conversation)
                return Response(serializer.data)

            serializer = self.get_serializer(conversation)
            return Response(
                serializer.data,
                status=status.HTTP_201_CREATED
            )

    @action(detail=True, methods=["post"], url_path="mark-read")
    def mark_read(self, request, pk=None):
        conversation = self.get_object()
        updated_count = conversation.messages.exclude(
            sender=request.user
        ).filter(is_read=False).update(is_read=True)
        return Response({"updated_count": updated_count})

class MessageViewSet(viewsets.ModelViewSet):
    serializer_class = MessageSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = MarketplacePagination

    def get_queryset(self):
        queryset = (
            Message.objects
            .filter(conversation__participants=self.request.user)
            .select_related(
                "sender",
                "conversation",
                "product",
                "reply_to",
                "reply_to__sender",
            )
            .prefetch_related("product__images")
            .order_by("created_at")
        )


        conversation_id = self.request.query_params.get("conversation")
        if conversation_id:
            queryset = queryset.filter(conversation_id=conversation_id)

        after_id = self.request.query_params.get("after")
        if after_id:
            try:
                after_id = int(after_id)
                queryset = queryset.filter(id__gt=after_id)
            except ValueError:
                return queryset.none()

        return queryset

    @action(detail=True, methods=["get"], url_path="attachment")
    def attachment(self, request, pk=None):
        message = self.get_object()
        if not message.attachment:
            return Response({"detail": "This message has no attachment."}, status=status.HTTP_404_NOT_FOUND)
        content_type = mimetypes.guess_type(message.attachment.name)[0]
        response = FileResponse(
            message.attachment.open("rb"),
            content_type=content_type or "application/octet-stream",
        )
        response["Content-Disposition"] = "inline"
        response["X-Content-Type-Options"] = "nosniff"
        return response



    def _cleanup_failed_attachment(
        self,
        instance,
        original_attachment_name=None,
    ):
        """
        Remove a newly uploaded attachment after an API operation fails,
        but only when no database record references the physical file.
        """
        if instance is None:
            return

        attachment = getattr(instance, "attachment", None)

        if not attachment or not attachment.name:
            return

        attachment_name = attachment.name

        if attachment_name == original_attachment_name:
            return

        try:
            using = instance._state.db or "default"

            still_referenced = (
                Message.objects
                .using(using)
                .filter(attachment=attachment_name)
                .exists()
            )

            if not still_referenced:
                attachment.storage.delete(attachment_name)

        except Exception:
            logger.exception(
                "Failed to clean up message attachment after an API operation failed: %s",
                attachment_name,
            )

    def perform_create(self, serializer):
        conversation_id = self.request.data.get("conversation")

        conversation = get_object_or_404(
            Conversation,
            id=conversation_id
        )

        if not conversation.has_participant(self.request.user):
            raise PermissionDenied(
                "You are not a participant in this conversation."
            )

        reply_to = serializer.validated_data.get("reply_to")
        if reply_to is not None and reply_to.conversation_id != conversation.id:
            raise ValidationError(
                {"reply_to": "You can only reply to a message in this conversation."}
            )

        product_id = self.request.data.get("product")

        product = None
        if product_id not in (None, ""):
            product = get_object_or_404(
                Product.objects.select_related("business__user"),
                id=product_id
            )

            participants = list(
                conversation.participants.all()
            )

            if len(participants) != 2:
                raise PermissionDenied(
                    "Product context requires a conversation between two users."
                )

            participant_ids = {user.id for user in participants}

            if product.business.user_id not in participant_ids:
                raise PermissionDenied(
                    "The listing owner must be a participant in this conversation."
                )

        try:
            with transaction.atomic():
                message = serializer.save(
                    sender=self.request.user,
                    conversation=conversation,
                    product=product
                )

                recipient = conversation.participants.exclude(
                    id=self.request.user.id
                ).first()

                if recipient:
                    create_notification(
                        recipient=recipient,
                        sender=self.request.user,
                        notification_type=Notification.MESSAGE,
                        message=f"{self.request.user.username} sent you a message.",
                        conversation=conversation,
                    )

        except Exception:
            self._cleanup_failed_attachment(
                getattr(serializer, "instance", None)
            )
            raise

    def perform_update(self, serializer):
        if serializer.instance.sender != self.request.user:
            raise PermissionDenied(
                "You can only edit your own messages."
            )

        original_attachment_name = (
            serializer.instance.attachment.name
            if serializer.instance.attachment
            else None
        )

        try:
            with transaction.atomic():
                serializer.save()

        except Exception:
            self._cleanup_failed_attachment(
                serializer.instance,
                original_attachment_name=original_attachment_name,
            )
            raise

    def perform_destroy(self, instance):
        if instance.sender != self.request.user:
            raise PermissionDenied(
                "You can only delete your own messages."
            )

        with transaction.atomic():
            instance.delete()

class ProductFavoriteViewSet(viewsets.ModelViewSet):
    serializer_class = ProductFavoriteSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = MarketplacePagination

    def get_queryset(self):
        queryset = ProductFavorite.objects.filter(
            user=self.request.user,
            product__business__is_suspended=False,
        ).select_related(
            "product",
            "product__business__campus_location",
            "product__business__school",
        )
        return _school_scoped_queryset(
            queryset, self.request.user, "product__business__school"
        )

    def perform_create(self, serializer):
        product_id = self.request.data.get("product")

        product = get_object_or_404(
            Product,
            id=product_id
        )

        if product.business.is_suspended:
            raise ValidationError("This listing is unavailable.")
        try:
            school = self.request.user.userprofile.school
        except UserProfile.DoesNotExist:
            school = None
        if school is None or product.business.school_id != school.id:
            raise PermissionDenied("This listing is not available at your school.")

        if ProductFavorite.objects.filter(
            user=self.request.user,
            product=product
        ).exists():
            raise ValidationError(
                "You have already favorited this product."
            )

        serializer.save(
            user=self.request.user,
            product=product
        )

class BusinessFollowViewSet(viewsets.ModelViewSet):
    serializer_class = BusinessFollowSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = MarketplacePagination

    def get_queryset(self):
        queryset = BusinessFollow.objects.filter(
            user=self.request.user
        ).select_related("business")
        return _school_scoped_queryset(
            queryset, self.request.user, "business__school"
        )

    def perform_create(self, serializer):
        business_id = self.request.data.get("business")

        business = get_object_or_404(
            BusinessProfile,
            id=business_id
        )

        if business.user == self.request.user:
            raise ValidationError(
                "You cannot follow your own business."
            )

        if business.is_suspended:
            raise ValidationError("This business profile is suspended.")
        try:
            school = self.request.user.userprofile.school
        except UserProfile.DoesNotExist:
            school = None
        if school is None or business.school_id != school.id:
            raise PermissionDenied("This business is not available at your school.")

        if BusinessFollow.objects.filter(
            user=self.request.user,
            business=business
        ).exists():
            raise ValidationError(
                "You are already following this business."
            )

        follow = serializer.save(
            user=self.request.user,
            business=business
        )

        create_notification(
            recipient=business.user,
            sender=self.request.user,
            notification_type=Notification.FOLLOW,
            message=f"{self.request.user.username} followed your business."
        )

    def perform_destroy(self, instance):
        # A community membership depends on following the business.
        CommunityMembership.objects.filter(
            user=self.request.user,
            business=instance.business,
        ).delete()
        instance.delete()


class CommunityViewSet(viewsets.ReadOnlyModelViewSet):
    """Community listings are available to followers and the business owner."""

    serializer_class = CommunitySerializer
    permission_classes = [IsAuthenticated]
    pagination_class = MarketplacePagination

    def get_queryset(self):
        user = self.request.user
        queryset = BusinessProfile.objects.filter(is_suspended=False).filter(
            Q(followers__user=user) | Q(user=user)
        ).select_related("user").distinct().order_by("name")
        return _school_scoped_queryset(queryset, user, "school")

    @action(detail=True, methods=["post"])
    def join(self, request, pk=None):
        business = self.get_object()
        if business.user_id == request.user.id:
            return Response({"detail": "You own this community."}, status=status.HTTP_200_OK)
        if not BusinessFollow.objects.filter(user=request.user, business=business).exists():
            raise PermissionDenied("Follow this business before joining its community.")
        membership, created = CommunityMembership.objects.get_or_create(
            user=request.user,
            business=business,
        )
        return Response(
            {"joined": True, "created": created, "joined_at": membership.joined_at},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=["post"])
    def leave(self, request, pk=None):
        business = self.get_object()
        if business.user_id == request.user.id:
            raise ValidationError("The business owner cannot leave their own community.")
        CommunityMembership.objects.filter(user=request.user, business=business).delete()
        return Response({"joined": False}, status=status.HTTP_200_OK)


class CommunityPostViewSet(viewsets.ModelViewSet):
    serializer_class = CommunityPostSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = MarketplacePagination
    http_method_names = ["get", "post", "delete", "head", "options"]

    def get_queryset(self):
        business_id = self.request.query_params.get("business")
        if not business_id:
            return CommunityPost.objects.none()
        user = self.request.user
        return CommunityPost.objects.filter(
            business_id=business_id,
            business__is_suspended=False,
        ).filter(
            Q(business__user=user) | Q(business__community_memberships__user=user)
        ).select_related("business", "author").distinct()

    def perform_create(self, serializer):
        business = get_object_or_404(
            BusinessProfile,
            id=self.request.data.get("business"),
            is_suspended=False,
        )
        if business.user_id != self.request.user.id:
            raise PermissionDenied("Only this business can publish community updates.")
        serializer.save(business=business, author=self.request.user)

    def perform_destroy(self, instance):
        if instance.business.user_id != self.request.user.id:
            raise PermissionDenied("Only the business can remove its community updates.")
        instance.delete()





class NotificationViewSet(viewsets.ModelViewSet):
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = MarketplacePagination
    http_method_names = ["get", "patch", "head", "options"]

    def get_queryset(self):
        return Notification.objects.filter(
            recipient=self.request.user
        ).select_related("sender")



class UnreadNotificationCountView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        count = Notification.objects.filter(
            recipient=request.user,
            is_read=False
        ).count()

        return Response({
            "unread_count": count
        })

class SearchView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        # 1. Read query parameters
        query = request.query_params.get("q", "").strip()
        category = request.query_params.get("category")
        listing_type = request.query_params.get("listing_type")
        min_price = request.query_params.get("min_price")
        max_price = request.query_params.get("max_price")
        ordering = request.query_params.get("ordering")

        # 2. Get the user's school
        try:
            school = request.user.userprofile.school
        except UserProfile.DoesNotExist:
            return Response(
                {"detail": "User profile not found."},
                status=404
             )

        if school is None:
            return Response(
                {"detail": "Please select a school first."},
                status=400
            )

        # 3. Base queryset
        products = Product.objects.filter(
            business__school=school,
            business__is_suspended=False,
            is_private=False,
            is_available=True,
        ).select_related("business__campus_location", "business__school")

        # 5. Extra filters
        if category:
            products = products.filter(category_id=category)

        if listing_type:
            products = products.filter(listing_type=listing_type)

        if min_price:
            products = products.filter(price__gte=min_price)

        if max_price:
            products = products.filter(price__lte=max_price)

        allowed_ordering = [
            "price",
            "-price",
            "created_at",
            "-created_at",
        ]

        if ordering in allowed_ordering:
            products = products.order_by(ordering)
        else:
            products = products.order_by("-created_at")
        # 6. Businesses
        businesses = BusinessProfile.objects.filter(
            school=school,
            is_suspended=False,
        ).select_related("school", "campus_location", "user", "category")
        if query:
            from .bluu_search import search_terms, rank_matches, product_fields, business_fields, filter_repair_results, apply_food_preferences
            terms = search_terms(query)
            products = rank_matches(products.select_related("category", "business"), terms, product_fields())
            businesses = rank_matches(businesses, terms, business_fields())
            products, businesses = filter_repair_results(terms, products, businesses)
            products, businesses = apply_food_preferences(query, products, businesses)
            if "food" in terms:
                businesses = list(businesses)
                seen = {b.pk for b in businesses}
                for listing in products:
                    if listing.business_id not in seen:
                        businesses.append(listing.business)
                        seen.add(listing.business_id)

        # 7. Return response
        serializer = SearchSerializer({
            "products": products,
            "businesses": businesses,
        })

        return Response(serializer.data)


class HomeFeedView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            school = request.user.userprofile.school
        except UserProfile.DoesNotExist:
            return Response(
                {"detail": "User profile not found."},
                status=404
            )

        if school is None:
            return Response(
                {"detail": "Please select a school first."},
                status=400
            )
        products = Product.objects.filter(
            business__school=school,
            business__is_suspended=False,
            is_available=True,
            is_private=False
            ).select_related(
                "business",
                "business__campus_location",
                "category",
            ).prefetch_related(
                "images",
            )
        all_listings = products.order_by("-created_at")[:100]
        new_arrivals = products.order_by("-created_at")[:10]
        popular = (
            products
            .annotate(
                num_views=Count("views")
            )
            .order_by("-num_views", "-created_at")[:10]
        )
        followed_businesses = BusinessFollow.objects.filter(
            user=request.user
            ).values_list(
                "business_id",
                flat=True
            )

        following = products.filter(
            business_id__in=followed_businesses
        ).order_by("-created_at")[:10]

        recommended = (
            products
            .annotate(
                avg_rating=Avg("business__reviews__rating"),
                num_views=Count("views", distinct=True),
            )
            .order_by(
                "-avg_rating",
                "-num_views",
                "-created_at",
            )[:10]
        )

        serializer = HomeFeedSerializer({
            "recommended": recommended,
            "popular": popular,
            "new_arrivals": new_arrivals,
            "following": following,
            "all_listings": all_listings,
        }, context={"request": request})

        return Response(serializer.data)


class AppVisitView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        AppVisit.objects.create(user=request.user)
        return Response({"recorded": True}, status=status.HTTP_201_CREATED)


class AdminAnalyticsView(APIView):

    permission_classes = [IsBluuBaseSuperAdmin]



    def get(self, request):

        today = timezone.localdate()

        start_date = today - timedelta(days=29)

        start_at = timezone.make_aware(

            timezone.datetime.combine(start_date, timezone.datetime.min.time())

        )



        def daily_counts(queryset, field):

            rows = (

                queryset.filter(**{f"{field}__gte": start_at})

                .annotate(day=TruncDate(field, tzinfo=timezone.get_current_timezone()))

                .values("day")

                .annotate(count=Count("id"))

                .order_by("day")

            )

            counts = {row["day"].isoformat(): row["count"] for row in rows}

            return [

                {"date": (start_date + timedelta(days=offset)).isoformat(),

                 "count": counts.get((start_date + timedelta(days=offset)).isoformat(), 0)}

                for offset in range(30)

            ]



        schools = list(School.objects.order_by("name").values("id", "name"))

        school_id = request.query_params.get("school")

        if school_id is not None:

            try:

                school_id = int(school_id)

            except (TypeError, ValueError):

                return Response({"detail": "Invalid school."}, status=400)

            if not any(school["id"] == school_id for school in schools):

                return Response({"detail": "School not found."}, status=404)



        regular_users = User.objects.filter(

            is_staff=False,

            is_superuser=False,

            admin_profile__isnull=True,

        )

        businesses = BusinessProfile.objects.all()

        visits = AppVisit.objects.all()

        reports = Report.objects.all()

        if school_id is not None:

            regular_users = regular_users.filter(userprofile__school_id=school_id)

            businesses = businesses.filter(school_id=school_id)

            visits = visits.filter(user__userprofile__school_id=school_id)

            reports = reports.filter(

                Q(business__school_id=school_id) |

                Q(product__business__school_id=school_id)

            )



        categories = businesses.values("category__name").annotate(

            count=Count("id")

        ).order_by("category__name")

        visits_daily = daily_counts(visits, "visited_at")

        pending = reports.filter(review_status=Report.PENDING)

        return Response({

            "schools": schools,

            "selected_school_id": school_id,

            "total_users": regular_users.count(),

            "total_business_profiles": businesses.count(),

            "app_visits_today": visits_daily[-1]["count"],

            "pending_reports": pending.count(),

            "pending_product_reports": pending.filter(report_type=Report.PRODUCT).count(),

            "pending_business_reports": pending.filter(report_type=Report.BUSINESS).count(),

            "users_registered_daily": daily_counts(regular_users, "date_joined"),

            "app_visits_daily": visits_daily,

            "business_profiles_by_category": [

                {"category": row["category__name"], "count": row["count"]}

                for row in categories

            ],

        })



class RecentlyViewedView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        views = (
            ProductView.objects
            .filter(
                user=request.user,
                product__business__is_suspended=False,
            )
            .select_related(
                "product",
                "product__business",
                "product__business__campus_location",
                "product__category",
            )
            .order_by("-viewed_at")
        )
        views = _school_scoped_queryset(
            views, request.user, "product__business__school"
        )

        # Keep one recent entry per listing, using its latest visit.
        recent_views = []
        seen_product_ids = set()
        for view in views.iterator():
            if view.product_id in seen_product_ids:
                continue
            seen_product_ids.add(view.product_id)
            recent_views.append(view)
            if len(recent_views) == 30:
                break

        serializer = RecentlyViewedSerializer(
            recent_views,
            many=True
        )

        return Response(serializer.data)


class RecentlyViewedBusinessesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        visits = (
            BusinessProfileVisit.objects
            .filter(user=request.user, business__is_suspended=False)
            .select_related(
                "business",
                "business__category",
                "business__school",
                "business__campus_location",
            )
            .order_by("-viewed_at")
        )
        visits = _school_scoped_queryset(
            visits, request.user, "business__school"
        )[:30]
        return Response([
            {
                "id": visit.id,
                "business": BusinessProfileSerializer(
                    visit.business, context={"request": request}
                ).data,
                "viewed_at": visit.viewed_at,
            }
            for visit in visits
        ])

class ReportViewSet(viewsets.ModelViewSet):
    serializer_class = ReportSerializer
    pagination_class = None
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        queryset = Report.objects.select_related(
            "reporter",
            "product",
            "business",
            "business__user",
            "business__school",
            "product__business__user",
            "product__business__school",
        ).order_by("-created_at")

        profile = get_active_admin_profile(self.request.user)
        if profile is None:
            return queryset.none()

        if profile.role == AdminProfile.SUPER_ADMIN:
            return queryset

        if profile.role != AdminProfile.SCHOOL_ADMIN:
            return queryset.none()

        assigned_school_ids = profile.schools.values_list("id", flat=True)
        return queryset.filter(
            Q(business__school_id__in=assigned_school_ids)
            | Q(product__business__school_id__in=assigned_school_ids)
        )

    def get_permissions(self):
        if self.action == "create":
            return [IsAuthenticated()]
        return [IsBluuBaseAdmin()]

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                report = serializer.save(reporter=self.request.user)

                if report.business_id:
                    school_id = report.business.school_id
                else:
                    school_id = report.product.business.school_id

                admin_profiles = AdminProfile.objects.filter(
                    is_active=True,
                    user__is_active=True,
                ).filter(
                    Q(role=AdminProfile.SUPER_ADMIN)
                    | Q(
                        role=AdminProfile.SCHOOL_ADMIN,
                        schools__id=school_id,
                    )
                ).select_related("user").distinct()

                reported_item = (
                    f'listing "{report.product.name}"'
                    if report.product_id
                    else f'business "{report.business.name}"'
                )

                for admin_profile in admin_profiles:
                    Notification.objects.create(
                        recipient=admin_profile.user,
                        sender=self.request.user,
                        notification_type=Notification.REPORT,
                        message=f"New report submitted for {reported_item}.",
                    )

                super_admin = AdminProfile.objects.filter(
                    role=AdminProfile.SUPER_ADMIN,
                    is_active=True,
                    user__is_active=True,
                ).exclude(
                    user_id=self.request.user.id
                ).select_related("user").order_by("id").first()

                if super_admin is not None:
                    _send_inbox_message(
                        super_admin.user,
                        self.request.user,
                        f"Thank you for reporting {reported_item}. The BluuBase "
                        "team has received your report and will investigate it.",
                    )
        except IntegrityError as error:
            cause = error.__cause__
            constraint_name = getattr(
                getattr(cause, "diag", None),
                "constraint_name",
                None,
            )

            duplicate_constraints = {
                "unique_pending_product_report_per_user",
                "unique_pending_business_report_per_user",
            }

            is_duplicate_report = (
                constraint_name in duplicate_constraints
            )

            if connection.vendor == "sqlite":
                is_duplicate_report = is_duplicate_report or str(error) in {
                    (
                        "UNIQUE constraint failed: "
                        "users_report.reporter_id, users_report.product_id"
                    ),
                    (
                        "UNIQUE constraint failed: "
                        "users_report.reporter_id, users_report.business_id"
                    ),
                }

            if is_duplicate_report:
                raise ValidationError({
                    "detail": "You already have a pending report for this item."
                })

            raise
    @action(detail=True, methods=["post"], url_path="set-priority")
    def set_priority(self, request, pk=None):
        report = self.get_object()

        priority = request.data.get("priority")
        valid_priorities = {
            choice[0] for choice in Report.PRIORITY_CHOICES
        }

        if priority not in valid_priorities:
            raise ValidationError({
                "priority": "Choose either 'normal' or 'critical'.",
            })

        with transaction.atomic():
            report = (
                self.get_queryset()
                .select_for_update(of=("self",))
                .get(pk=report.pk)
            )

            # Check the current value only after acquiring the row lock.
            if report.priority == priority:
                return Response(
                    ReportSerializer(
                        report,
                        context=self.get_serializer_context(),
                    ).data
                )

            report.priority = priority
            report.priority_changed_at = timezone.now()
            report.priority_changed_by = request.user
            report.save(update_fields=[
                "priority",
                "priority_changed_at",
                "priority_changed_by",
            ])

        return Response(
            ReportSerializer(
                report,
                context=self.get_serializer_context(),
            ).data
        )

    @action(detail=True, methods=["post"], url_path="review")
    def review(self, request, pk=None):
        report = self.get_object()

        outcome = request.data.get("outcome")
        if outcome not in (Report.REVIEWED, Report.DISMISSED):
            raise ValidationError({
                "outcome": "Choose 'reviewed' or 'dismissed'.",
            })

        reporter_notified = False
        owner_notified = False

        with transaction.atomic():
            # Re-fetch through the scoped queryset and lock the report.
            report = (
                self.get_queryset()
                .select_for_update(of=("self",))
                .get(pk=report.pk)
            )

            if report.review_status != Report.PENDING:
                raise ValidationError({
                    "detail": "This report has already been reviewed.",
                })

            report.review_status = outcome
            report.reviewed_at = timezone.now()
            report.reviewed_by = request.user
            report.save(update_fields=[
                "review_status",
                "reviewed_at",
                "reviewed_by",
            ])

            if outcome == Report.DISMISSED:
                business = report.business
                if business is None and report.product_id:
                    business = report.product.business

                reported_item = (
                    f'listing "{report.product.name}"'
                    if report.product_id
                    else f'business "{business.name}"'
                )

                if report.reporter_id != request.user.id:
                    reporter_notified = _send_inbox_message(
                        request.user,
                        report.reporter,
                        f"Thank you for reporting {reported_item}. The BluuBase "
                        "team reviewed it and did not find a violation, so no "
                        "action was taken.",
                    )

                if business is not None and business.user_id != request.user.id:
                    owner_message = (
                        f'The BluuBase team reviewed a report concerning your '
                        f'business profile "{business.name}" and did not find '
                        "a violation. No action was taken against your "
                        "business profile or listings. The reporter's identity "
                        "is not shared."
                    )

                    if business.user_id == report.reporter_id:
                        owner_notified = reporter_notified
                    else:
                        owner_notified = _send_inbox_message(
                            request.user,
                            business.user,
                            owner_message,
                        )

        response_data = ReportSerializer(
            report,
            context=self.get_serializer_context(),
        ).data
        response_data["reporter_notified"] = reporter_notified
        response_data["owner_notified"] = owner_notified
        return Response(response_data)

    @action(detail=True, methods=["post"], url_path="suspend-business")
    def suspend_business(self, request, pk=None):
        reason = str(request.data.get("reason", "")).strip()
        if not reason:
            raise ValidationError({"reason": "A suspension reason is required."})
        if len(reason) > 5000:
            raise ValidationError({"reason": "The reason cannot exceed 5000 characters."})

        report = self.get_object()
        business = report.business
        if business is None and report.product_id:
            business = report.product.business
        if business is None:
            raise ValidationError("This report is not linked to a business.")

        owner_message_sent = False
        reporters_notified = 0
        pending_reports_actioned = 0

        with transaction.atomic():
            business = (
                type(business).objects
                .select_for_update()
                .select_related("school", "user")
                .get(pk=business.pk)
            )

            active_suspension = (
                BusinessSuspension.objects
                .select_for_update()
                .filter(
                    business=business,
                    unsuspended_at__isnull=True,
                )
                .first()
            )

            if business.is_suspended:
                if active_suspension is not None:
                    return Response({
                        "detail": "This business profile is already suspended.",
                        "business_id": business.id,
                        "is_suspended": True,
                        "suspension_id": active_suspension.id,
                        "already_suspended": True,
                    })

                raise ValidationError({
                    "detail": (
                        "This business is marked as suspended but has no "
                        "active suspension audit record. A Super Admin must "
                        "reconcile the suspension history before another "
                        "moderation action can be taken."
                    )
                })

            if active_suspension is not None:
                raise ValidationError({
                    "detail": (
                        "An active suspension audit record exists, but this "
                        "business is not marked as suspended. Reconcile the "
                        "inconsistent suspension history before suspending it."
                    )
                })

            business.is_suspended = True
            business.save(update_fields=["is_suspended"])

            active_suspension = BusinessSuspension.objects.create(
                business=business,
                business_name=business.name,
                school=business.school,
                school_name=(
                    business.school.name if business.school else ""
                ),
                suspended_by=request.user,
                reason=reason,
                suspended_at=timezone.now(),
            )

            related_reports = Report.objects.filter(
                Q(business=business) | Q(product__business=business)
            )

            pending_reporter_ids = list(
                related_reports.filter(
                    review_status=Report.PENDING,
                ).values_list("reporter_id", flat=True).distinct()
            )

            pending_reports_actioned = related_reports.filter(
                review_status=Report.PENDING,
            ).update(
                review_status=Report.ACTION_TAKEN,
                reviewed_at=timezone.now(),
                reviewed_by=request.user,
            )

            owner_message_sent = _send_inbox_message(
                request.user,
                business.user,
                (
                    f'Your business profile "{business.name}" has been '
                    "suspended following an administrator review. "
                    f"Reason: {reason} "
                    "Your user account remains active. You may contact "
                    "the BluuBase team if you believe this decision "
                    "was made in error."
                ),
            )

            reporters = User.objects.filter(
                id__in=pending_reporter_ids,
            ).exclude(id=request.user.id)

            for reporter in reporters:
                if _send_inbox_message(
                    request.user,
                    reporter,
                    (
                        f"We have investigated your report concerning "
                        f"{business.name} and taken moderation action. "
                        "Thank you for helping keep BluuBase safe."
                    ),
                ):
                    reporters_notified += 1

        return Response({
            "detail": "Business profile suspended.",
            "business_id": business.id,
            "is_suspended": True,
            "suspension_id": active_suspension.id,
            "owner_message_sent": owner_message_sent,
            "reporters_notified": reporters_notified,
            "pending_reports_actioned": pending_reports_actioned,
        })

    @action(detail=True, methods=["post"], url_path="unsuspend-business")
    def unsuspend_business(self, request, pk=None):
        reason = str(request.data.get("unsuspension_reason", "")).strip()
        if not reason:
            raise ValidationError({
                "unsuspension_reason": "An unsuspension reason is required."
            })
        if len(reason) > 5000:
            raise ValidationError({
                "unsuspension_reason": "The reason cannot exceed 5000 characters."
            })

        report = self.get_object()
        business = report.business
        if business is None and report.product_id:
            business = report.product.business
        if business is None:
            raise ValidationError("This report is not linked to a business.")

        with transaction.atomic():
            business = (
                type(business).objects
                .select_for_update()
                .select_related("school", "user")
                .get(pk=business.pk)
            )

            active_suspension = (
                BusinessSuspension.objects
                .select_for_update()
                .filter(
                    business=business,
                    unsuspended_at__isnull=True,
                )
                .order_by("-suspended_at", "-id")
                .first()
            )

            if not business.is_suspended:
                if active_suspension is None:
                    return Response({
                        "detail": "This business profile is not suspended.",
                        "business_id": business.id,
                        "is_suspended": False,
                        "message_sent": False,
                    })

                active_suspension.unsuspended_by = request.user
                active_suspension.unsuspended_at = timezone.now()
                active_suspension.unsuspension_reason = reason
                active_suspension.save(update_fields=[
                    "unsuspended_by",
                    "unsuspended_at",
                    "unsuspension_reason",
                ])

                return Response({
                    "detail": (
                        "The existing suspension audit record was reconciled. "
                        "This business was already unsuspended."
                    ),
                    "business_id": business.id,
                    "is_suspended": False,
                    "suspension_id": active_suspension.id,
                    "audit_reconciled": True,
                    "message_sent": False,
                })

            if active_suspension is None:
                raise ValidationError({
                    "detail": (
                        "No active suspension audit record exists. "
                        "The suspension history must be reconciled "
                        "before this business can be unsuspended."
                    )
                })

            active_suspension.unsuspended_by = request.user
            active_suspension.unsuspended_at = timezone.now()
            active_suspension.unsuspension_reason = reason
            active_suspension.save(update_fields=[
                "unsuspended_by",
                "unsuspended_at",
                "unsuspension_reason",
            ])

            business.is_suspended = False
            business.save(update_fields=["is_suspended"])

            message_sent = _send_inbox_message(
                request.user,
                business.user,
                (
                    f'Your business profile "{business.name}" has been '
                    "unsuspended following an administrator review. "
                    f"Reason: {reason} "
                    "Your business profile is available to customers again."
                ),
            )

        return Response({
            "detail": "Business profile unsuspended.",
            "business_id": business.id,
            "is_suspended": False,
            "suspension_id": active_suspension.id,
            "message_sent": message_sent,
        })


# BluuBase administrator management and business moderation.

class AdminManagementViewSet(viewsets.ModelViewSet):
    """
    Super Admin-only management of BluuBase administrator accounts.
    """

    serializer_class = AdminProfileManagementSerializer
    permission_classes = [IsBluuBaseSuperAdmin]
    http_method_names = ["get", "post", "put", "patch", "delete", "head", "options"]

    def get_queryset(self):
        return (
            AdminProfile.objects
            .select_related("user", "created_by")
            .prefetch_related("schools")
            .order_by("-created_at", "-id")
        )

    def create(self, request, *args, **kwargs):
        with transaction.atomic():
            # Serialize admin creation against concurrent last-admin changes.
            self._active_super_admin_ids()
            return super().create(request, *args, **kwargs)

    def _active_super_admin_ids(self):
        # Lock every existing Super Admin profile, including inactive ones.
        # This serializes competing reactivation requests even when no
        # Super Admin is currently active.
        profiles = list(
            AdminProfile.objects
            .select_for_update()
            .select_related("user")
            .filter(role=AdminProfile.SUPER_ADMIN)
            .order_by("id")
        )

        # Match the database constraint: every active profile occupies the slot.
        return [
            profile.id
            for profile in profiles
            if profile.is_active
        ]

    def _prevent_removing_last_active_super_admin(
        self,
        instance,
        new_role,
        new_is_active,
    ):
        # Match the database constraint, which checks profile.is_active.
        currently_active_super_admin = (
            instance.role == AdminProfile.SUPER_ADMIN
            and instance.is_active
        )

        will_remain_active_super_admin = (
            new_role == AdminProfile.SUPER_ADMIN
            and new_is_active
        )

        if (
            currently_active_super_admin
            and not will_remain_active_super_admin
        ):
            active_ids = self._active_super_admin_ids()
            if len(active_ids) <= 1:
                raise ValidationError(
                    "You cannot deactivate, demote, or remove the last active Super Admin."
                )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)

        with transaction.atomic():
            # Lock active Super Admins first, in a consistent order.
            # This serializes competing changes to the last-admin safeguard.
            self._active_super_admin_ids()

            instance = self.get_object()
            instance = (
                AdminProfile.objects
                .select_for_update()
                .select_related("user")
                .get(pk=instance.pk)
            )

            serializer = self.get_serializer(
                instance,
                data=request.data,
                partial=partial,
            )
            serializer.is_valid(raise_exception=True)

            new_role = serializer.validated_data.get(
                "role",
                instance.role,
            )
            new_is_active = serializer.validated_data.get(
                "is_active",
                instance.is_active,
            )

            if instance.user_id == request.user.id:
                if (
                    new_role != instance.role
                    or not new_is_active
                ):
                    raise ValidationError(
                        "You cannot demote or deactivate your own administrator account."
                    )

            self._prevent_removing_last_active_super_admin(
                instance,
                new_role,
                new_is_active,
            )

            self.perform_update(serializer)

        return Response(serializer.data)

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        with transaction.atomic():
            # Lock active Super Admins first, in a consistent order.
            # This serializes competing changes to the last-admin safeguard.
            self._active_super_admin_ids()

            instance = self.get_object()
            instance = (
                AdminProfile.objects
                .select_for_update()
                .select_related("user")
                .get(pk=instance.pk)
            )

            if instance.user_id == request.user.id:
                raise ValidationError(
                    "You cannot delete your own administrator account."
                )

            if (
                instance.role == AdminProfile.SUPER_ADMIN
                and instance.is_active
            ):
                active_ids = self._active_super_admin_ids()
                if len(active_ids) <= 1:
                    raise ValidationError(
                        "You cannot delete the last active Super Admin."
                    )

            # Soft-deactivate the admin while preserving the user and related records.
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])

        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=True,
        methods=["post"],
        url_path="transfer-super-admin",
    )
    def transfer_super_admin(self, request, pk=None):
        """
        Atomically transfer Super Admin control to an existing inactive
        Super Admin profile. Both accounts and their history are retained.
        """
        with transaction.atomic():
            # Lock all existing Super Admin profiles in a consistent order.
            self._active_super_admin_ids()

            target = self.get_object()
            target = (
                AdminProfile.objects
                .select_for_update()
                .select_related("user")
                .get(pk=target.pk)
            )

            current = (
                AdminProfile.objects
                .select_for_update()
                .select_related("user")
                .filter(
                    user=request.user,
                    role=AdminProfile.SUPER_ADMIN,
                )
                .first()
            )

            if (
                current is None
                or not current.is_active
                or not current.user.is_active
            ):
                raise ValidationError(
                    "Only the currently active Super Admin can transfer control."
                )

            # Fail closed if the unique active-profile slot is inconsistent.
            active_profile_ids = list(
                AdminProfile.objects
                .filter(
                    role=AdminProfile.SUPER_ADMIN,
                    is_active=True,
                )
                .order_by("id")
                .values_list("id", flat=True)
            )

            if (
                len(active_profile_ids) != 1
                or active_profile_ids[0] != current.pk
            ):
                raise ValidationError(
                    "Super Admin records are inconsistent. "
                    "Resolve the active profile state before transferring control."
                )

            if target.pk == current.pk:
                raise ValidationError(
                    "Choose a different Super Admin account."
                )

            if target.role != AdminProfile.SUPER_ADMIN:
                raise ValidationError(
                    "The target must already have a Super Admin profile."
                )

            if target.is_active:
                raise ValidationError(
                    "The target Super Admin profile must be inactive."
                )

            if not target.user.is_active:
                raise ValidationError(
                    "The target user account must be active before "
                    "Super Admin control can be transferred."
                )

            # Release the unique active-profile slot first.
            current.is_active = False
            current.save(update_fields=["is_active", "updated_at"])

            # Normalize Django staff privileges without changing either
            # underlying User account's active status.
            target.user.is_staff = True
            target.user.is_superuser = False
            target.user.save(update_fields=["is_staff", "is_superuser"])

            target.is_active = True
            target.save(update_fields=["is_active", "updated_at"])

        return Response({
            "detail": "Super Admin control transferred successfully.",
            "previous_super_admin_profile_id": current.pk,
            "new_super_admin_profile_id": target.pk,
        }, status=status.HTTP_200_OK)

class BusinessModerationViewSet(viewsets.GenericViewSet):
    """
    Admin-only business moderation.

    Super Admins can moderate every school.
    School Admins can moderate only their assigned schools.
    """

    permission_classes = [IsBluuBaseAdmin]
    http_method_names = ["get", "post", "head", "options"]

    def get_queryset(self):
        queryset = BusinessProfile.objects.select_related(
            "user",
            "school",
            "category",
        ).order_by("-id")

        profile = get_active_admin_profile(self.request.user)

        if profile is None:
            return queryset.none()

        if profile.role == AdminProfile.SUPER_ADMIN:
            return queryset

        if profile.role == AdminProfile.SCHOOL_ADMIN:
            return queryset.filter(school__in=profile.schools.all())

        return queryset.none()

    def _required_reason(self, request, field_name):
        reason = request.data.get(field_name)

        if not isinstance(reason, str) or not reason.strip():
            raise ValidationError({
                field_name: "A reason is required."
            })

        reason = reason.strip()

        if len(reason) > 5000:
            raise ValidationError({
                field_name: "The reason cannot exceed 5000 characters."
            })

        return reason

    def _business_data(self, business):
        active_suspension = (
            BusinessSuspension.objects
            .filter(
                business=business,
                unsuspended_at__isnull=True,
            )
            .select_related("suspended_by", "reconciled_by")
            .first()
        )

        pending_reports = Report.objects.filter(
            Q(business=business) | Q(product__business=business),
            review_status=Report.PENDING,
        )

        return {
            "id": business.id,
            "name": business.name,
            "school": business.school.name if business.school else None,
            "owner_username": business.user.username,
            "is_suspended": business.is_suspended,
            "pending_report_count": pending_reports.count(),
            "critical_report_count": pending_reports.filter(
                priority=Report.PRIORITY_CRITICAL,
            ).count(),
            "active_suspension": (
                {
                    "id": active_suspension.id,
                    "reason": active_suspension.reason,
                    "suspended_at": active_suspension.suspended_at,
                    "suspended_by": (
                        active_suspension.suspended_by.username
                        if active_suspension.suspended_by else None
                    ),
                    "is_legacy_import": active_suspension.is_legacy_import,
                    "is_reconciled": active_suspension.is_reconciled,
                    "reconciled_at": active_suspension.reconciled_at,
                    "reconciled_by": (
                        active_suspension.reconciled_by.username
                        if active_suspension.reconciled_by else None
                    ),
                    "reconciliation_note": (
                        active_suspension.reconciliation_note
                    ),
                }
                if active_suspension else None
            ),
        }

    def list(self, request):
        businesses = self.get_queryset()

        data = [
            self._business_data(business)
            for business in businesses
        ]

        return Response(data)

    def retrieve(self, request, pk=None):
        business = self.get_object()
        data = self._business_data(business)

        history = (
            BusinessSuspension.objects
            .filter(business=business)
            .select_related(
                "suspended_by",
                "unsuspended_by",
                "reconciled_by",
            )
        )

        data["suspension_history"] = [
            {
                "id": record.id,
                "reason": record.reason,
                "suspended_at": record.suspended_at,
                "suspended_by": (
                    record.suspended_by.username
                    if record.suspended_by else None
                ),
                "unsuspended_at": record.unsuspended_at,
                "unsuspended_by": (
                    record.unsuspended_by.username
                    if record.unsuspended_by else None
                ),
                "unsuspension_reason": record.unsuspension_reason,
                "is_legacy_import": record.is_legacy_import,
                "is_reconciled": record.is_reconciled,
                "reconciled_at": record.reconciled_at,
                "reconciled_by": (
                    record.reconciled_by.username
                    if record.reconciled_by else None
                ),
                "reconciliation_note": record.reconciliation_note,
            }
            for record in history
        ]

        return Response(data)

    @action(
        detail=True,
        methods=["post"],
        url_path="reconcile-suspension",
        permission_classes=[IsBluuBaseSuperAdmin],
    )
    def reconcile_suspension(self, request, pk=None):
        note = self._required_reason(request, "reconciliation_note")
        business = self.get_object()

        with transaction.atomic():
            business = (
                self.get_queryset()
                .select_for_update()
                .get(pk=business.pk)
            )

            if not business.is_suspended:
                raise ValidationError({
                    "detail": (
                        "This business is not marked as suspended. "
                        "This reconciliation action only reconstructs "
                        "missing audit history for an already suspended "
                        "business."
                    )
                })

            active_suspension = (
                BusinessSuspension.objects
                .select_for_update()
                .filter(
                    business=business,
                    unsuspended_at__isnull=True,
                )
                .first()
            )

            reconciled_at = timezone.now()

            if active_suspension is not None:
                if (
                    not active_suspension.is_legacy_import
                    or active_suspension.is_reconciled
                ):
                    raise ValidationError({
                        "detail": (
                            "An active suspension audit record already exists. "
                            "No reconciliation is necessary."
                        )
                    })

                # Reconcile the imported legacy row in place. Preserve its
                # original marker and unknown suspension provenance.
                active_suspension.is_reconciled = True
                active_suspension.reconciled_at = reconciled_at
                active_suspension.reconciled_by = request.user
                active_suspension.reconciliation_note = note
                active_suspension.save(update_fields=[
                    "is_reconciled",
                    "reconciled_at",
                    "reconciled_by",
                    "reconciliation_note",
                ])
                suspension = active_suspension
            else:
                suspension = BusinessSuspension.objects.create(
                    business=business,
                    business_name=business.name,
                    school=business.school,
                    school_name=(
                        business.school.name if business.school else ""
                    ),
                    suspended_by=None,
                    suspended_at=None,
                    reason="",
                    is_reconciled=True,
                    reconciled_at=reconciled_at,
                    reconciled_by=request.user,
                    reconciliation_note=note,
                )

        return Response({
            "detail": "Suspension audit history reconciled.",
            "business_id": business.id,
            "is_suspended": True,
            "suspension_id": suspension.id,
            "audit_reconciled": True,
            "reconciled_at": suspension.reconciled_at,
            "reconciled_by": request.user.username,
        })

    @action(detail=True, methods=["post"], url_path="suspend")
    def suspend(self, request, pk=None):
        reason = self._required_reason(request, "reason")

        # get_object() enforces the admin's school scope before locking.
        business = self.get_object()

        with transaction.atomic():
            business = (
                self.get_queryset()
                .select_for_update()
                .get(pk=business.pk)
            )

            active_suspension = (
                BusinessSuspension.objects
                .select_for_update()
                .filter(
                    business=business,
                    unsuspended_at__isnull=True,
                )
                .first()
            )

            if business.is_suspended:
                if active_suspension is not None:
                    return Response({
                        "detail": "This business is already suspended.",
                        "business_id": business.id,
                        "is_suspended": True,
                        "suspension_id": active_suspension.id,
                        "already_suspended": True,
                    })

                raise ValidationError({
                    "detail": (
                        "This business is marked as suspended but has no "
                        "active suspension audit record. A Super Admin must "
                        "reconcile the suspension history before another "
                        "moderation action can be taken."
                    )
                })

            if active_suspension is not None:
                raise ValidationError({
                    "detail": (
                        "An active suspension audit record exists, but this "
                        "business is not marked as suspended. Reconcile the "
                        "inconsistent suspension history before suspending it."
                    )
                })

            business.is_suspended = True
            business.save(update_fields=["is_suspended"])

            active_suspension = BusinessSuspension.objects.create(
                business=business,
                business_name=business.name,
                school=business.school,
                school_name=(
                    business.school.name if business.school else ""
                ),
                suspended_by=request.user,
                reason=reason,
                suspended_at=timezone.now(),
            )

            related_reports = Report.objects.filter(
                Q(business=business) | Q(product__business=business)
            )

            pending_reports_actioned = related_reports.filter(
                review_status=Report.PENDING,
            ).count()

            pending_reporter_ids = list(
                related_reports.filter(
                    review_status=Report.PENDING,
                ).values_list("reporter_id", flat=True).distinct()
            )

            # Only pending reports change status. Reviewed and dismissed
            # reports remain untouched as part of the moderation history.
            related_reports.filter(
                review_status=Report.PENDING,
            ).update(
                review_status=Report.ACTION_TAKEN,
                reviewed_at=timezone.now(),
                reviewed_by=request.user,
            )

            owner_message_sent = _send_inbox_message(
                request.user,
                business.user,
                (
                    f'Your business profile "{business.name}" has been '
                    "suspended following an administrator review. "
                    f"Reason: {reason} "
                    "Your user account remains active. You may contact "
                    "the BluuBase team if you believe this decision "
                    "was made in error."
                ),
            )

            reporters_notified = 0
            reporters = User.objects.filter(
                id__in=pending_reporter_ids,
            ).exclude(id=request.user.id)

            for reporter in reporters:
                if _send_inbox_message(
                    request.user,
                    reporter,
                    (
                        f"We have investigated your report concerning "
                        f"{business.name} and taken moderation action. "
                        "Thank you for helping keep BluuBase safe."
                    ),
                ):
                    reporters_notified += 1

        return Response({
            "detail": "Business profile suspended.",
            "business_id": business.id,
            "is_suspended": True,
            "suspension_id": active_suspension.id,
            "owner_message_sent": owner_message_sent,
            "reporters_notified": reporters_notified,
            "pending_reports_actioned": pending_reports_actioned,
        })

    @action(detail=True, methods=["post"], url_path="unsuspend")
    def unsuspend(self, request, pk=None):
        reason = self._required_reason(
            request,
            "unsuspension_reason",
        )

        business = self.get_object()

        with transaction.atomic():
            business = (
                self.get_queryset()
                .select_for_update()
                .get(pk=business.pk)
            )

            active_suspension = (
                BusinessSuspension.objects
                .select_for_update()
                .filter(
                    business=business,
                    unsuspended_at__isnull=True,
                )
                .first()
            )

            if not business.is_suspended:
                if active_suspension is None:
                    return Response({
                        "detail": "This business is not suspended.",
                        "business_id": business.id,
                        "is_suspended": False,
                    })

                # Reconcile an open audit record when the business flag
                # already says it is unsuspended.
                active_suspension.unsuspended_by = request.user
                active_suspension.unsuspended_at = timezone.now()
                active_suspension.unsuspension_reason = reason
                active_suspension.save(update_fields=[
                    "unsuspended_by",
                    "unsuspended_at",
                    "unsuspension_reason",
                ])

                return Response({
                    "detail": (
                        "The existing suspension audit record was reconciled. "
                        "This business was already unsuspended."
                    ),
                    "business_id": business.id,
                    "is_suspended": False,
                    "suspension_id": active_suspension.id,
                    "audit_reconciled": True,
                })

            if active_suspension is None:
                raise ValidationError({
                    "detail": (
                        "No active suspension audit record exists. "
                        "The suspension history must be reconciled "
                        "before this business can be unsuspended."
                    )
                })

            active_suspension.unsuspended_by = request.user
            active_suspension.unsuspended_at = timezone.now()
            active_suspension.unsuspension_reason = reason
            active_suspension.save(update_fields=[
                "unsuspended_by",
                "unsuspended_at",
                "unsuspension_reason",
            ])

            business.is_suspended = False
            business.save(update_fields=["is_suspended"])

            owner_message_sent = _send_inbox_message(
                request.user,
                business.user,
                (
                    f'Your business profile "{business.name}" has been '
                    "unsuspended following an administrator review. "
                    f"Reason: {reason} "
                    "Your business profile is available to customers again."
                ),
            )

        return Response({
            "detail": "Business profile unsuspended.",
            "business_id": business.id,
            "is_suspended": False,
            "suspension_id": active_suspension.id,
            "owner_message_sent": owner_message_sent,
        })

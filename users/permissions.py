from rest_framework.permissions import BasePermission, SAFE_METHODS
from rest_framework import permissions
from .models import AdminProfile





class IsOwnerOrReadOnly(BasePermission):
    """
    Anyone can view products.
    Only the owner of the business can update or delete.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True

        return obj.business.user == request.user


class IsBusinessOwnerOrReadOnly(BasePermission):
    """
    Anyone can read.
    Only the owner of the business can edit/delete.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True

        return obj.business.user == request.user


class IsBusinessOwner(BasePermission):
    """
    Anyone can view a business profile.
    Only the owner can modify it.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True

        return obj.user == request.user


class IsReviewOwner(BasePermission):
    """
    Only the owner of a review can edit or delete it.
    """

    def has_object_permission(self, request, view, obj):
        if request.method in SAFE_METHODS:
            return True

        return obj.user == request.user


def get_active_admin_profile(user):
    """
    Return the user's active BluuBase admin profile.
    Django staff/superuser flags alone never grant BluuBase admin access.
    """
    if not user or not user.is_authenticated or not user.is_active:
        return None

    try:
        profile = user.admin_profile
    except AdminProfile.DoesNotExist:
        return None

    if not profile.is_active:
        return None

    if profile.role not in {
        AdminProfile.SUPER_ADMIN,
        AdminProfile.SCHOOL_ADMIN,
    }:
        return None

    return profile


class IsBluuBaseAdmin(BasePermission):
    """Allow only active BluuBase administrators."""

    def has_permission(self, request, view):
        return get_active_admin_profile(request.user) is not None


class IsBluuBaseSuperAdmin(BasePermission):
    """Allow only active BluuBase Super Admins."""

    def has_permission(self, request, view):
        profile = get_active_admin_profile(request.user)

        return (
            profile is not None
            and profile.role == AdminProfile.SUPER_ADMIN
        )
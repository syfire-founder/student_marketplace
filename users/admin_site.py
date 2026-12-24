from django.contrib.admin import AdminSite

from users.permissions import get_active_admin_profile


class BluuBaseAdminSite(AdminSite):
    def has_permission(self, request):
        return (
            super().has_permission(request)
            and get_active_admin_profile(request.user) is not None
        )

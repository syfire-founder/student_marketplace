from django.db.models import Q
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import AdminProfile, School
from .permissions import IsBluuBaseSuperAdmin


class SchoolAdminDirectoryView(APIView):
    permission_classes = [IsBluuBaseSuperAdmin]

    def get(self, request):
        qs = AdminProfile.objects.filter(role=AdminProfile.SCHOOL_ADMIN).select_related(
            "user"
        ).prefetch_related("school_assignments__school").order_by("user__username")
        school = request.query_params.get("school")
        if school is not None:
            try:
                school_id = int(school)
            except (ValueError, TypeError):
                return Response({"detail": "Invalid school."}, status=400)
            if not School.objects.filter(pk=school_id).exists():
                return Response({"detail": "School not found."}, status=404)
            qs = qs.filter(school_assignments__school_id=school_id)
        status = request.query_params.get("status", "all")
        if status not in ("all", "active", "inactive"):
            return Response({"detail": "Invalid status."}, status=400)
        if status != "all":
            qs = qs.filter(is_active=status == "active")
        search = request.query_params.get("search", "").strip()[:100]
        if search:
            qs = qs.filter(Q(user__username__icontains=search) | Q(user__email__icontains=search) |
                           Q(user__first_name__icontains=search) | Q(user__last_name__icontains=search))
        base = AdminProfile.objects.filter(role=AdminProfile.SCHOOL_ADMIN)
        total = base.count()
        active = base.filter(is_active=True).count()
        results = []
        for profile in qs:
            results.append({
                "id": profile.pk, "name": profile.user.get_full_name() or profile.user.username,
                "email": profile.user.email, "is_active": profile.is_active,
                "created_at": profile.created_at,
                "schools": [{"id": a.school_id, "name": a.school.name, "assigned_at": a.created_at}
                            for a in profile.school_assignments.all()],
            })
        return Response({"counts": {"total": total, "active": active, "inactive": total-active,
                                   "schools": School.objects.filter(admin_assignments__admin_profile__role=AdminProfile.SCHOOL_ADMIN).distinct().count()},
                         "results": results})

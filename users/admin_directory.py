from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db.models import Q
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import School
from .permissions import IsBluuBaseSuperAdmin


class SuperAdminUsersView(APIView):
    permission_classes = [IsBluuBaseSuperAdmin]

    def get(self, request):
        school_id = request.query_params.get("school")
        if school_id is not None:
            try:
                school_id = int(school_id)
            except (TypeError, ValueError):
                return Response({"detail": "Invalid school."}, status=400)
            if not School.objects.filter(pk=school_id).exists():
                return Response({"detail": "School not found."}, status=404)

        users = User.objects.filter(
            is_staff=False, is_superuser=False, admin_profile__isnull=True,
        ).select_related("userprofile__school", "businessprofile").order_by("username", "id")
        if school_id is not None:
            users = users.filter(userprofile__school_id=school_id)
        search = request.query_params.get("search", "").strip()[:100]
        if search:
            users = users.filter(
                Q(username__icontains=search) | Q(email__icontains=search) |
                Q(businessprofile__name__icontains=search)
            )

        page = Paginator(users, 25).get_page(request.query_params.get("page", 1))
        results = []
        for user in page.object_list:
            profile = getattr(user, "userprofile", None)
            business = getattr(user, "businessprofile", None)
            school = profile.school if profile and profile.school_id else None
            results.append({
                "id": user.pk,
                "username": user.username,
                "email": user.email,
                "joined_at": user.date_joined,
                "is_active": user.is_active,
                "school": {"id": school.pk, "name": school.name} if school else None,
                "business_name": business.name if business else None,
            })
        return Response({
            "count": page.paginator.count,
            "page": page.number,
            "pages": page.paginator.num_pages,
            "results": results,
        })

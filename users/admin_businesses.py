from django.core.paginator import Paginator
from django.db.models import Count, Q
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import BusinessProfile, Category, School
from .permissions import IsBluuBaseSuperAdmin


class SuperAdminBusinessesView(APIView):
    permission_classes = [IsBluuBaseSuperAdmin]

    def get(self, request):
        school = request.query_params.get("school")
        category = request.query_params.get("category")
        for value, model, label in ((school, School, "school"), (category, Category, "category")):
            if value is not None:
                try:
                    pk = int(value)
                except (ValueError, TypeError):
                    return Response({"detail": f"Invalid {label}."}, status=400)
                if not model.objects.filter(pk=pk).exists():
                    return Response({"detail": f"{label.title()} not found."}, status=404)

        status_filter = request.query_params.get("status", "all")
        if status_filter not in ("all", "active", "suspended"):
            return Response({"detail": "Invalid status."}, status=400)

        businesses = BusinessProfile.objects.select_related(
            "user", "school", "category"
        ).annotate(listing_count=Count("products")).order_by("name", "id")
        if school is not None:
            businesses = businesses.filter(school_id=int(school))
        if category is not None:
            businesses = businesses.filter(category_id=int(category))
        if status_filter != "all":
            businesses = businesses.filter(is_suspended=status_filter == "suspended")
        search = request.query_params.get("search", "").strip()[:100]
        if search:
            businesses = businesses.filter(
                Q(name__icontains=search) | Q(user__username__icontains=search)
                | Q(user__email__icontains=search)
            )

        page = Paginator(businesses, 25).get_page(request.query_params.get("page", 1))
        results = []
        for business in page.object_list:
            logo = request.build_absolute_uri(business.logo.url) if business.logo else None
            results.append({
                "id": business.pk,
                "name": business.name,
                "logo": logo,
                "description": business.description,
                "owner": business.user.username,
                "school": {"id": business.school_id, "name": business.school.name},
                "category": {"id": business.category_id, "name": business.category.name},
                "listing_count": business.listing_count,
                "is_suspended": business.is_suspended,
            })
        return Response({
            "count": page.paginator.count,
            "page": page.number,
            "pages": page.paginator.num_pages,
            "categories": list(Category.objects.order_by("name").values("id", "name")),
            "results": results,
        })

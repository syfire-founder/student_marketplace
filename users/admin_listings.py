from django.core.paginator import Paginator
from django.db.models import Q
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Category, Product, School
from .permissions import IsBluuBaseSuperAdmin


class SuperAdminListingsView(APIView):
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

        kind = request.query_params.get("type", "all")
        availability = request.query_params.get("availability", "all")
        if kind not in ("all", Product.PRODUCT, Product.SERVICE):
            return Response({"detail": "Invalid listing type."}, status=400)
        if availability not in ("all", "available", "unavailable"):
            return Response({"detail": "Invalid availability."}, status=400)

        listings = Product.objects.select_related(
            "business__user", "business__school", "category"
        ).prefetch_related("images").order_by("-created_at", "-id")
        if school is not None:
            listings = listings.filter(business__school_id=int(school))
        if category is not None:
            listings = listings.filter(category_id=int(category))
        if kind != "all":
            listings = listings.filter(listing_type=kind)
        if availability != "all":
            listings = listings.filter(is_available=availability == "available")
        search = request.query_params.get("search", "").strip()[:100]
        if search:
            listings = listings.filter(Q(name__icontains=search) | Q(business__name__icontains=search))

        page = Paginator(listings, 25).get_page(request.query_params.get("page", 1))
        results = []
        for listing in page.object_list:
            results.append({
                "id": listing.pk,
                "name": listing.name,
                "description": listing.description,
                "price": str(listing.price) if listing.price is not None else None,
                "listing_type": listing.listing_type,
                "is_available": listing.is_available,
                "is_private": listing.is_private,
                "images": [
                    request.build_absolute_uri(image.image.url)
                    for image in listing.images.all() if image.image
                ],
                "category": {"id": listing.category_id, "name": listing.category.name}
                    if listing.category_id else None,
                "business": {
                    "id": listing.business_id,
                    "name": listing.business.name,
                    "owner": listing.business.user.username,
                    "is_suspended": listing.business.is_suspended,
                },
                "school": {
                    "id": listing.business.school_id,
                    "name": listing.business.school.name,
                },
                "created_at": listing.created_at,
            })
        return Response({
            "count": page.paginator.count,
            "page": page.number,
            "pages": page.paginator.num_pages,
            "categories": list(Category.objects.order_by("name").values("id", "name")),
            "results": results,
        })

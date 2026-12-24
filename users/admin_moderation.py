from django.core.paginator import Paginator
from django.db.models import Q
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Report, School
from .permissions import IsBluuBaseSuperAdmin


class SuperAdminReportsView(APIView):
    permission_classes = [IsBluuBaseSuperAdmin]

    def get(self, request):
        params = request.query_params
        reports = Report.objects.select_related(
            "reporter", "business__school", "product__business__school", "reviewed_by"
        ).order_by("-created_at", "-id")
        school = params.get("school")
        if school is not None:
            try:
                school_id = int(school)
            except (ValueError, TypeError):
                return Response({"detail": "Invalid school."}, status=400)
            if not School.objects.filter(pk=school_id).exists():
                return Response({"detail": "School not found."}, status=404)
            reports = reports.filter(Q(business__school_id=school_id) | Q(product__business__school_id=school_id))
        counts = {key: reports.filter(review_status__in=values).count() for key, values in {
            "pending": [Report.PENDING],
            "resolved": [Report.REVIEWED, Report.ACTION_TAKEN],
            "dismissed": [Report.DISMISSED],
        }.items()}
        counts["total"] = reports.count()
        status = params.get("status", "all")
        statuses = {"pending": [Report.PENDING], "resolved": [Report.REVIEWED, Report.ACTION_TAKEN], "dismissed": [Report.DISMISSED]}
        if status != "all":
            if status not in statuses:
                return Response({"detail": "Invalid status."}, status=400)
            reports = reports.filter(review_status__in=statuses[status])
        kind = params.get("type", "all")
        if kind not in ("all", Report.PRODUCT, Report.BUSINESS):
            return Response({"detail": "Invalid type."}, status=400)
        if kind != "all":
            reports = reports.filter(report_type=kind)
        search = params.get("search", "").strip()[:100]
        if search:
            reports = reports.filter(Q(product__name__icontains=search) | Q(business__name__icontains=search) | Q(reporter__username__icontains=search) | Q(reason__icontains=search) | Q(product__business__name__icontains=search))
        page = Paginator(reports, 25).get_page(params.get("page", 1))
        results = []
        for report in page.object_list:
            business = report.business if report.business_id else report.product.business
            results.append({
                "id": report.pk, "type": report.report_type,
                "target": report.product.name if report.product_id else business.name,
                "business": business.name, "school": business.school.name,
                "reporter": report.reporter.username, "reason": report.reason,
                "status": report.review_status, "priority": report.priority,
                "created_at": report.created_at, "reviewed_at": report.reviewed_at,
                "reviewed_by": report.reviewed_by.username if report.reviewed_by_id else None,
            })
        return Response({"counts": counts, "results": results, "page": page.number, "pages": page.paginator.num_pages, "count": page.paginator.count})

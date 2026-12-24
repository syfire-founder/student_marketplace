from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from django.shortcuts import get_object_or_404
from .models import School, UserProfile, BusinessProfile, Product, Report
from .permissions import IsBluuBaseSuperAdmin
from django.db.models import Q


class SchoolSerializer(serializers.ModelSerializer):
    class Meta:
        model = School
        fields = ["id", "name", "location", "is_active"]
        read_only_fields = ["id"]

    def validate_name(self, value):
        value = value.strip()
        qs = School.objects.filter(name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("A school with this name already exists.")
        return value


def school_data(school):
    data = dict(SchoolSerializer(school).data)
    data.update({
        "users": UserProfile.objects.filter(school=school).count(),
        "businesses": BusinessProfile.objects.filter(school=school).count(),
        "listings": Product.objects.filter(business__school=school).count(),
        "pending_reports": Report.objects.filter(review_status=Report.PENDING).filter(
            Q(business__school=school) | Q(product__business__school=school)
        ).count(),
    })
    return data


class SuperAdminSchoolsView(APIView):
    permission_classes = [IsBluuBaseSuperAdmin]

    def get(self, request):
        qs = School.objects.all()
        status = request.query_params.get("status", "all")
        if status not in ("all", "active", "inactive"):
            return Response({"detail": "Invalid status."}, status=400)
        if status != "all":
            qs = qs.filter(is_active=status == "active")
        search = request.query_params.get("search", "").strip()[:100]
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(location__icontains=search))
        total = School.objects.count()
        active = School.objects.filter(is_active=True).count()
        return Response({"counts": {"total": total, "active": active, "inactive": total-active},
                         "results": [school_data(s) for s in qs.order_by("name")]})

    def post(self, request):
        serializer = SchoolSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        school = serializer.save()
        return Response(school_data(school), status=201)


class SuperAdminSchoolDetailView(APIView):
    permission_classes = [IsBluuBaseSuperAdmin]

    def get(self, request, pk):
        return Response(school_data(get_object_or_404(School, pk=pk)))

    def patch(self, request, pk):
        school = get_object_or_404(School, pk=pk)
        serializer = SchoolSerializer(school, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        return Response(school_data(serializer.save()))

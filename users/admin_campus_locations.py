from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import CampusLocation, School
from .permissions import IsBluuBaseSuperAdmin


class CampusLocationEditorSerializer(serializers.ModelSerializer):
    class Meta:
        model = CampusLocation
        fields = ["id", "name", "is_other"]
        read_only_fields = ["id"]

    def validate_name(self, value):
        value = value.strip()
        qs = CampusLocation.objects.filter(school=self.context["school"], name__iexact=value)
        if self.instance:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError("This location already exists for this school.")
        return value


class SchoolLocationsView(APIView):
    permission_classes = [IsBluuBaseSuperAdmin]

    def get(self, request, school_id):
        school = get_object_or_404(School, pk=school_id)
        return Response(CampusLocationEditorSerializer(school.campus_locations.all(), many=True).data)

    def post(self, request, school_id):
        school = get_object_or_404(School, pk=school_id)
        serializer = CampusLocationEditorSerializer(data=request.data, context={"school": school})
        serializer.is_valid(raise_exception=True)
        serializer.save(school=school)
        return Response(serializer.data, status=201)

    def patch(self, request, school_id, pk):
        school = get_object_or_404(School, pk=school_id)
        location = get_object_or_404(CampusLocation, pk=pk, school=school)
        serializer = CampusLocationEditorSerializer(location, data=request.data, partial=True, context={"school": school})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)

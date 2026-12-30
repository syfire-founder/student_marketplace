import hashlib
from datetime import timedelta
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import BluuRequest, BluuInvitation, BluuUpdate, BusinessProfile, Notification, UserProfile
from .bluu_search import search_terms, query_terms, document_terms, request_summary


def request_data(item):
    return {"id": item.pk, "description": item.description, "status": item.status,
            "created_at": item.created_at, "expires_at": item.expires_at}


def current_status(item):
    if item.status == "searching" and item.expires_at <= timezone.now():
        item.status = "expired"
        item.save(update_fields=["status"])
    return item.status


class BluuRequestsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        items = BluuRequest.objects.filter(requester=request.user).order_by("-created_at")[:50]
        results = []
        for item in items:
            current_status(item)
            data = request_data(item)
            data["responses"] = [
                {"id": inv.pk, "business": inv.business.name, "status": inv.status,
                 "conversation": inv.conversation_id}
                for inv in item.invitations.select_related("business").filter(status="accepted")
            ]
            data["notified_count"] = item.invitations.count()
            results.append(data)
        return Response(results)

    @transaction.atomic
    def post(self, request):
        description = str(request.data.get("description", "")).strip()[:500]
        if not description:
            return Response({"detail": "Describe what you need."}, status=400)
        profile = UserProfile.objects.filter(user=request.user).first()
        if not profile or not profile.school_id:
            return Response({"detail": "Select a school first."}, status=400)
        fingerprint = hashlib.sha256(" ".join(description.lower().split()).encode()).hexdigest()
        existing = BluuRequest.objects.filter(requester=request.user, school_id=profile.school_id,
            fingerprint=fingerprint, status="searching", expires_at__gt=timezone.now()).first()
        if existing:
            return Response({**request_data(existing), "notified_count": existing.invitations.count()})
        terms = query_terms(description)
        businesses = BusinessProfile.objects.filter(school_id=profile.school_id, is_suspended=False,
            user__is_active=True).select_related("category", "user").prefetch_related("products__category")
        scored = []
        for b in businesses:
            if b.user_id == request.user.id:
                continue
            text = " ".join([b.name, b.description or "", b.category.name if b.category_id else ""])
            words = document_terms(text)
            for p in b.products.all():
                if p.is_available and not p.is_private:
                    words |= document_terms(" ".join([p.name, p.description or "", p.category.name if p.category_id else ""]))
            score = len(terms & words)
            if score:
                scored.append((score, b))
        scored.sort(key=lambda pair: (-pair[0], pair[1].pk))
        item = BluuRequest.objects.create(requester=request.user, school_id=profile.school_id,
            description=description, fingerprint=fingerprint, expires_at=timezone.now()+timedelta(days=7))
        summary = request_summary(description)
        count = min(len(scored), 10)
        BluuUpdate.objects.create(recipient=request.user, request=item, kind="sent",
            text=(f"I’ve sent your request to {count} {'business' if count == 1 else 'businesses'}. "
                  f"Your request was: “{description}”. I’ll let you know when someone can help."
                  if count else f"I couldn’t find a business to ask about “{description}” in your school yet."))
        for _, business in scored[:10]:
            invitation = BluuInvitation.objects.create(request=item, business=business)
            BluuUpdate.objects.create(recipient=business.user, request=item, invitation=invitation, kind="offer",
                text=f"Hi {business.user.username}, a customer is looking for {summary}. Is this something you can help with?")
            Notification.objects.create(recipient=business.user, sender=request.user,
                notification_type=Notification.MESSAGE, message="Bluu has a new customer request for your business.")
        return Response({**request_data(item), "notified_count": min(len(scored), 10)}, status=201)


class BluuRequestCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        item = get_object_or_404(BluuRequest, pk=pk, requester=request.user)
        item.status = "closed"
        item.save(update_fields=["status"])
        return Response(request_data(item))


class BluuBusinessRequestsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        invitations = BluuInvitation.objects.filter(business__user=request.user).select_related("request").order_by("-request__created_at")[:50]
        return Response([{**request_data(inv.request), "invitation_id": inv.pk,
                          "response_status": inv.status, "conversation": inv.conversation_id,
                          "requester_username": inv.request.requester.username}
                         for inv in invitations])

    @transaction.atomic
    def post(self, request, pk):
        inv = get_object_or_404(BluuInvitation.objects.select_for_update(), pk=pk, business__user=request.user)
        if current_status(inv.request) != "searching" or inv.status != "pending":
            return Response({"detail": "This request is no longer available."}, status=400)
        outcome = request.data.get("outcome")
        if outcome not in ("accepted", "declined"):
            return Response({"detail": "Invalid response."}, status=400)
        inv.status = outcome
        inv.responded_at = timezone.now()
        inv.save(update_fields=["status", "responded_at"])
        if outcome == "accepted":
            from .views import _get_or_create_direct_conversation
            conversation = _get_or_create_direct_conversation(inv.request.requester, inv.business.user)
            if conversation is not None:
                inv.conversation = conversation
                inv.save(update_fields=["conversation"])
            BluuUpdate.objects.create(recipient=inv.request.requester, request=inv.request,
                invitation=inv, kind="found",
                text=f"Good news! {inv.business.name} can help with “{inv.request.description}”. You can message them to discuss the details.")
            BluuUpdate.objects.create(recipient=request.user, request=inv.request,
                invitation=inv, kind="contact",
                text=f"Thanks for offering to help, {request.user.username}. You can now contact {inv.request.requester.username} about their request.")
            Notification.objects.create(recipient=inv.request.requester, sender=request.user,
                notification_type=Notification.MESSAGE, message=f"{inv.business.name} can help with your Bluu request.")
        else:
            BluuUpdate.objects.create(recipient=request.user, request=inv.request, invitation=inv,
                kind="info", text="Thanks for letting me know. I won’t send this request to your business again.")
        return Response({"status": outcome})


class BluuConnectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        inv = get_object_or_404(BluuInvitation, pk=pk, status="accepted")
        if request.user.id not in (inv.request.requester_id, inv.business.user_id):
            return Response({"detail": "Request not found."}, status=404)
        from .views import _get_or_create_direct_conversation
        conversation = _get_or_create_direct_conversation(inv.request.requester, inv.business.user)
        if conversation is None:
            return Response({"detail": "Could not start conversation."}, status=400)
        inv.conversation = conversation
        inv.save(update_fields=["conversation"])
        return Response({"conversation": conversation.pk})


class BluuUpdatesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        updates = BluuUpdate.objects.filter(recipient=request.user).order_by("-created_at")[:100]
        results = []
        for u in updates:
            inv = u.invitation
            action = None
            if inv and u.kind == "offer" and inv.business.user_id == request.user.id:
                if inv.status == "pending" and inv.request.status == "searching" and inv.request.expires_at > timezone.now():
                    action = "respond"
            if inv and u.kind in ("found", "contact") and inv.status == "accepted":
                if request.user.id in (inv.request.requester_id, inv.business.user_id):
                    action = "chat"
            results.append({"id": u.pk, "text": u.text, "created_at": u.created_at,
                "is_read": u.is_read, "request_id": u.request_id, "kind": u.kind,
                "invitation_id": u.invitation_id, "action": action,
                "contact_name": (inv.business.name if u.kind == "found" else inv.request.requester.username) if inv else None})
        return Response(results)

    def post(self, request):
        BluuUpdate.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
        return Response({"ok": True})

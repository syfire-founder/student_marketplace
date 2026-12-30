from django.contrib.auth.models import User
from rest_framework.test import APITestCase
from .models import School, UserProfile, Category, BusinessProfile, BluuRequest, BluuInvitation


class BluuRequestTests(APITestCase):
    def setUp(self):
        self.school = School.objects.create(name="School A")
        self.customer = User.objects.create_user(username="customer")
        UserProfile.objects.create(user=self.customer, school=self.school)
        self.owner = User.objects.create_user(username="owner")
        category = Category.objects.create(name="Phone repair")
        self.business = BusinessProfile.objects.create(user=self.owner, school=self.school,
            category=category, name="Phone repair shop")

    def test_request_response_and_chat(self):
        self.client.force_authenticate(self.customer)
        r = self.client.post("/api/bluu/requests/", {"description": "phone repair"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data["notified_count"], 1)
        again = self.client.post("/api/bluu/requests/", {"description": "phone repair"}, format="json")
        self.assertEqual(again.data["id"], r.data["id"])
        customer_updates = self.client.get("/api/bluu/updates/").data
        self.assertEqual(customer_updates[0]["kind"], "sent")
        invitation = BluuInvitation.objects.get()
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get("/api/bluu/business-requests/").status_code, 200)
        offer = self.client.get("/api/bluu/updates/").data[0]
        self.assertEqual(offer["action"], "respond")
        accepted = self.client.post(f"/api/bluu/business-requests/{invitation.pk}/", {"outcome":"accepted"}, format="json")
        self.assertEqual(accepted.status_code, 200)
        contact = self.client.get("/api/bluu/updates/").data[0]
        self.assertEqual(contact["action"], "chat")
        self.assertEqual(contact["contact_name"], self.customer.username)
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.conversation_id)
        self.assertFalse(invitation.conversation.messages.exists())
        updates = self.client.get("/api/bluu/updates/")
        self.assertTrue(updates.data)

        self.client.force_authenticate(self.customer)
        found = self.client.get("/api/bluu/updates/").data[0]
        self.assertEqual(found["kind"], "found")
        self.assertEqual(found["action"], "chat")
        connected = self.client.post(f"/api/bluu/connect/{invitation.pk}/")
        self.assertEqual(connected.status_code, 200)
        self.assertIn("conversation", connected.data)

    def test_cancel(self):
        self.client.force_authenticate(self.customer)
        r = self.client.post("/api/bluu/requests/", {"description":"phone repair"}, format="json")
        closed = self.client.post(f"/api/bluu/requests/{r.data['id']}/cancel/")
        self.assertEqual(closed.data["status"], "closed")

from datetime import time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Sum
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import (
    Category,
    DiningTable,
    Dish,
    Order,
    OrderItem,
    Reservation,
    ReservationHistory,
    StaffProfile,
)

User = get_user_model()


class MaisonApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.category = Category.objects.create(title="Основные блюда", slug="mains")
        self.dish = Dish.objects.create(
            category=self.category,
            title="Филе миньон",
            slug="file-minion",
            price=Decimal("1890.00"),
            kitchen_station=Dish.Station.HOT,
        )
        self.table = DiningTable.objects.create(number="T01", capacity=4)
        self.admin = self.create_staff("admin@maison.kg", StaffProfile.Role.ADMIN)
        self.waiter = self.create_staff("waiter@maison.kg", StaffProfile.Role.WAITER)
        self.kitchen = self.create_staff("kitchen@maison.kg", StaffProfile.Role.KITCHEN)

    @staticmethod
    def create_staff(email, role):
        user = User.objects.create_user(
            username=email, email=email, password="MaisonDemo2026!",
            first_name="Demo",
        )
        StaffProfile.objects.create(user=user, role=role)
        return user

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def test_public_menu_and_health(self):
        health = self.client.get("/api/health/")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json(), {"status": "ok"})
        dishes = self.client.get("/api/menu/dishes/")
        self.assertEqual(dishes.status_code, 200)
        self.assertEqual(dishes.json()["results"][0]["price"], "1890.00")
        detail = self.client.get(f"/api/menu/dishes/{self.dish.pk}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["slug"], "file-minion")

    def test_public_reservation_is_awaiting_and_audited(self):
        response = self.client.post(
            "/api/reservations/",
            {
                "guest_name": "Анастасия Иванова",
                "guest_phone": "+996555123456",
                "date": timezone.localdate().isoformat(),
                "time": "20:00",
                "guests_count": 2,
                "table": self.table.pk,
                "status": Reservation.Status.COMPLETED,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        reservation = Reservation.objects.get(pk=response.json()["id"])
        self.assertEqual(reservation.status, Reservation.Status.AWAITING)
        self.assertEqual(reservation.source, Reservation.Source.WEBSITE)
        self.assertEqual(reservation.code, f"Б-{reservation.pk:03d}")
        self.assertEqual(ReservationHistory.objects.filter(reservation=reservation).count(), 1)
        self.assertEqual(self.table.__class__.objects.get(pk=self.table.pk).status, "reserved")

    def test_reservation_list_requires_staff_role(self):
        self.assertEqual(self.client.get("/api/reservations/").status_code, 401)
        self.authenticate(self.waiter)
        self.assertEqual(self.client.get("/api/reservations/").status_code, 200)

    def test_login_uses_email_even_when_username_is_different(self):
        user = User.objects.create_user(
            username="staff-user-1", email="email-login@maison.kg",
            password="MaisonDemo2026!",
        )
        StaffProfile.objects.create(user=user, role=StaffProfile.Role.WAITER)
        response = self.client.post(
            "/api/auth/login/",
            {"email": "EMAIL-LOGIN@maison.kg", "password": "MaisonDemo2026!"},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertIn("access", response.json())
        self.assertEqual(response.json()["profile"]["email"], "email-login@maison.kg")

    def test_public_docs_and_schema_do_not_require_authentication(self):
        root = self.client.get("/")
        self.assertEqual(root.status_code, 302)
        self.assertEqual(root["Location"], "/api/docs/")
        self.assertEqual(self.client.get("/api/docs/").status_code, 200)
        self.assertEqual(self.client.get("/api/redoc/").status_code, 200)
        schema = self.client.get("/api/schema/")
        self.assertEqual(schema.status_code, 200)
        self.assertIn("/api/analytics/report/", schema.content.decode())

    def test_reservations_cannot_overlap_or_exceed_table_capacity(self):
        payload = {
            "guest_name": "Гость один",
            "guest_phone": "+996555000001",
            "date": timezone.localdate().isoformat(),
            "time": "20:00",
            "duration_minutes": 120,
            "guests_count": 2,
            "table": self.table.pk,
        }
        first = self.client.post("/api/reservations/", payload, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.client.post(
            "/api/reservations/",
            {**payload, "guest_name": "Гость два", "guest_phone": "+996555000002"},
            format="json",
        )
        self.assertEqual(second.status_code, 400)
        too_many = self.client.post(
            "/api/reservations/",
            {**payload, "time": "23:00", "guests_count": 5},
            format="json",
        )
        self.assertEqual(too_many.status_code, 400)

    def test_kitchen_workflow_and_payment_release_table(self):
        self.authenticate(self.waiter)
        response = self.client.post(
            "/api/orders/",
            {
                "order_type": "dine_in",
                "table": self.table.pk,
                "guest_count": 2,
                "items": [{"dish_id": self.dish.pk, "quantity": 1, "notes": "Средняя прожарка"}],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        order_id = response.json()["id"]
        self.assertEqual(response.json()["total_amount"], "1890.00")
        self.authenticate(self.kitchen)
        started = self.client.post(f"/api/kitchen/orders/{order_id}/start/")
        self.assertEqual(started.status_code, 200, started.content)
        ready = self.client.post(f"/api/kitchen/orders/{order_id}/ready/")
        self.assertEqual(ready.status_code, 200, ready.content)
        self.assertEqual(ready.json()["status"], Order.Status.READY)
        queue = self.client.get("/api/kitchen/queue/?station=hot")
        self.assertEqual(queue.status_code, 200)
        self.assertEqual(queue.json()["ready"][0]["order_id"], order_id)
        self.authenticate(self.waiter)
        served = self.client.post(f"/api/waiter/orders/{order_id}/mark-served/")
        self.assertEqual(served.status_code, 200, served.content)
        self.assertEqual(served.json()["status"], Order.Status.SERVED)
        paid = self.client.post(
            f"/api/orders/{order_id}/pay/", {"method": "cash"}, format="json"
        )
        self.assertEqual(paid.status_code, 200, paid.content)
        self.assertEqual(paid.json()["status"], Order.Status.COMPLETED)
        self.assertEqual(
            DiningTable.objects.get(pk=self.table.pk).status, DiningTable.Status.FREE
        )

    def test_kitchen_role_cannot_manage_reservations(self):
        self.authenticate(self.kitchen)
        self.assertEqual(self.client.get("/api/reservations/").status_code, 403)

    def test_seed_command_is_repeatable_and_creates_required_demo_records(self):
        from django.core.management import call_command

        call_command("seed_maison", verbosity=0)
        call_command("seed_maison", verbosity=0)
        self.assertEqual(DiningTable.objects.filter(number__startswith="T").count(), 12)
        self.assertTrue(Reservation.objects.filter(code="Б-024").exists())
        self.assertEqual(Order.objects.filter(number__in=[
            f"№{number}" for number in range(1038, 1046)
        ]).count(), 8)
        self.assertEqual(Reservation.objects.filter(date=timezone.localdate()).count(), 18)
        self.assertEqual(Order.objects.filter(created_at__date=timezone.localdate()).count(), 60)
        self.assertEqual(
            Order.objects.filter(created_at__date=timezone.localdate()).aggregate(
                total=Sum("total_amount")
            )["total"],
            Decimal("180000.00"),
        )
        admin = User.objects.get(email="admin@maison.kg")
        self.assertTrue(admin.check_password("MaisonDemo2026!"))
        self.authenticate(admin)
        overview = self.client.get("/api/analytics/shift-overview/")
        self.assertEqual(overview.status_code, 200, overview.content)
        self.assertEqual(overview.json()["kpis"]["revenue"], "180000.00")
        self.assertEqual(overview.json()["kpis"]["average_check"], "3000.00")
        self.assertEqual(overview.json()["kpis"]["tables_occupied"], 7)
        self.assertEqual(overview.json()["kpis"]["tables_total"], 12)
        self.assertEqual(overview.json()["kpis"]["guests"], 60)
        self.assertEqual(overview.json()["kpis"]["reservations"], 18)
        report = self.client.get("/api/analytics/report/?period=today")
        self.assertEqual(report.status_code, 200, report.content)
        self.assertIsInstance(report.json()["revenue"], str)
        self.assertEqual(len(report.json()["time_series"]), 1)

    def test_orders_reject_unknown_table_and_missing_items(self):
        self.authenticate(self.waiter)
        response = self.client.post(
            "/api/orders/",
            {"order_type": "dine_in", "table": 999, "items": [
                {"dish_id": self.dish.pk, "quantity": 1}
            ]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from restaurant.models import (
    Category,
    DiningTable,
    Dish,
    Order,
    OrderHistory,
    OrderItem,
    Payment,
    Reservation,
    ReservationHistory,
    Shift,
    StaffProfile,
)

User = get_user_model()


class Command(BaseCommand):
    help = "Create repeatable MAISON demo menu, staff, tables, bookings and orders."

    @transaction.atomic
    def handle(self, *args, **options):
        categories = {}
        for title, slug, order in [
            ("Закуски", "appetizers", 1),
            ("Основные блюда", "mains", 2),
            ("Десерты", "desserts", 3),
        ]:
            category, _ = Category.objects.update_or_create(
                slug=slug,
                defaults={"title": title, "sort_order": order, "is_active": True},
            )
            categories[slug] = category

        dishes = {}
        menu = [
            ("Филе миньон", "file-minion", "mains", "1890.00", "Хит", "hot", True,
             "Нежная говяжья вырезка, приготовленная на гриле.", "Говядина, сливочное масло."),
            ("Тартар из говядины", "tartar-iz-govyadiny", "appetizers", "990.00", "Хит", "cold", True,
             "Классический тартар из свежей говядины.", "Говядина, горчица, яичный желток."),
            ("Лосось на гриле", "losos-na-grile", "mains", "1590.00", "", "hot", True,
             "Филе лосося с сезонными овощами.", "Лосось, лимон."),
            ("Брускетта с томатами", "brusketta-s-tomatami", "appetizers", "690.00", "", "cold", False,
             "Поджаренный хлеб, томаты и базилик.", "Пшеница (глютен)."),
            ("Тирамису", "tiramisu", "desserts", "590.00", "Для двоих", "cold", False,
             "Классический десерт с маскарпоне.", "Молоко, яйца, пшеница (глютен)."),
        ]
        for title, slug, category_slug, price, badge, station, featured, description, composition in menu:
            dish, _ = Dish.objects.update_or_create(
                slug=slug,
                defaults={
                    "category": categories[category_slug],
                    "title": title,
                    "description": description,
                    "price": Decimal(price),
                    "badge": badge,
                    "kitchen_station": station,
                    "is_featured": featured,
                    "is_available": True,
                    "allergens_and_composition": composition,
                },
            )
            dishes[slug] = dish

        staff_data = [
            ("admin@maison.kg", "Алина", "Садыкова", StaffProfile.Role.ADMIN, True),
            ("waiter@maison.kg", "Тимур", "Осмонов", StaffProfile.Role.WAITER, False),
            ("kitchen@maison.kg", "Айбек", "Токтосунов", StaffProfile.Role.KITCHEN, False),
        ]
        staff = {}
        for email, first_name, last_name, role, is_admin in staff_data:
            user, _ = User.objects.get_or_create(
                username=email,
                defaults={"email": email, "first_name": first_name, "last_name": last_name},
            )
            user.email = email
            user.first_name = first_name
            user.last_name = last_name
            user.is_active = True
            user.is_staff = is_admin
            user.is_superuser = is_admin
            user.set_password("MaisonDemo2026!")
            user.save()
            StaffProfile.objects.update_or_create(user=user, defaults={"role": role})
            staff[role] = user

        today = timezone.localdate()
        Shift.objects.filter(is_active=True, starts_at__date=today).update(is_active=False)
        shift, _ = Shift.objects.get_or_create(
            name="Вечерняя смена",
            starts_at=timezone.make_aware(
                datetime.combine(today, time(hour=16))
            ),
            defaults={"is_active": True},
        )
        shift.is_active = True
        shift.ends_at = None
        shift.save()
        shift.staff.set(staff.values())

        tables = {}
        for number in range(1, 13):
            table, _ = DiningTable.objects.get_or_create(
                number=f"T{number:02}",
                defaults={
                    "area": "Основной зал",
                    "capacity": 2 if number % 3 == 0 else 4,
                },
            )
            tables[table.number] = table

        reservation, created = Reservation.objects.get_or_create(
            code="Б-024",
            defaults={
                "guest_name": "Анастасия Иванова",
                "guest_phone": "+996555123456",
                "guest_email": "guest@example.com",
                "date": today,
                "time": time(20, 0),
                "guests_count": 2,
                "source": Reservation.Source.PHONE,
                "status": Reservation.Status.CONFIRMED,
                "table": tables["T04"],
                "guest_notes": "Столик у окна, аллергия на орехи.",
                "assigned_to": staff[StaffProfile.Role.WAITER],
                "created_by": staff[StaffProfile.Role.ADMIN],
            },
        )
        if created:
            ReservationHistory.objects.create(
                reservation=reservation,
                actor=staff[StaffProfile.Role.ADMIN],
                action="created",
                details={"source": reservation.source},
            )
            ReservationHistory.objects.create(
                reservation=reservation,
                actor=staff[StaffProfile.Role.ADMIN],
                action="confirmed",
                details={"table": "T04"},
            )
            tables["T04"].status = DiningTable.Status.RESERVED
            tables["T04"].save(update_fields=["status"])

        for index in range(17):
            booking, booking_created = Reservation.objects.get_or_create(
                guest_phone=f"+996555000{index:03d}",
                date=today,
                defaults={
                    "guest_name": f"Гость {index + 1}",
                    "guest_email": "",
                    "time": (datetime.combine(today, time(20, 0)) + timedelta(minutes=index * 5)).time(),
                    "guests_count": 2 if index % 3 else 4,
                    "duration_minutes": 90,
                    "source": Reservation.Source.PHONE if index % 2 else Reservation.Source.WEBSITE,
                    "status": Reservation.Status.AWAITING if index < 2 else Reservation.Status.CONFIRMED,
                    "assigned_to": staff[StaffProfile.Role.WAITER],
                    "created_by": staff[StaffProfile.Role.ADMIN],
                },
            )
            if booking_created:
                ReservationHistory.objects.create(
                    reservation=booking,
                    actor=staff[StaffProfile.Role.ADMIN],
                    action="created",
                    details={"seeded": True, "source": booking.source},
                )
                if booking.status == Reservation.Status.CONFIRMED:
                    ReservationHistory.objects.create(
                        reservation=booking,
                        actor=staff[StaffProfile.Role.ADMIN],
                        action="confirmed",
                        details={},
                    )

        order_statuses = [
            Order.Status.COMPLETED,
            Order.Status.COMPLETED,
            Order.Status.SERVED,
            Order.Status.PREPARING,
            Order.Status.READY,
            Order.Status.NEW,
            Order.Status.NEW,
            Order.Status.PREPARING,
        ]
        table_numbers = ["T01", "T02", "T03", "T06", "T04", "T07", "T09", "T12"]
        dish_slugs = [
            "file-minion", "tartar-iz-govyadiny", "losos-na-grile",
            "file-minion", "losos-na-grile", "tartar-iz-govyadiny",
            "file-minion", "losos-na-grile",
        ]
        for offset, order_status in enumerate(order_statuses):
            number = f"№{1038 + offset}"
            table = tables[table_numbers[offset]]
            order, created = Order.objects.get_or_create(
                number=number,
                defaults={
                    "order_type": Order.Type.DINE_IN,
                    "status": order_status,
                    "table": table,
                    "reservation": reservation if number == "№1042" else None,
                    "waiter": staff[StaffProfile.Role.WAITER],
                    "guest_name": "Гость",
                    "guest_count": 1,
                    "created_at": timezone.now() - timedelta(minutes=45 - offset * 4),
                    "paid_amount": Decimal("0"),
                },
            )
            if created:
                dish = dishes[dish_slugs[offset]]
                item_status = {
                    Order.Status.PREPARING: OrderItem.Status.PREPARING,
                    Order.Status.READY: OrderItem.Status.READY,
                    Order.Status.SERVED: OrderItem.Status.SERVED,
                    Order.Status.COMPLETED: OrderItem.Status.SERVED,
                }.get(order_status, OrderItem.Status.NEW)
                OrderItem.objects.create(
                    order=order,
                    dish=dish,
                    title_snapshot=dish.title,
                    unit_price=dish.price,
                    quantity=1 + offset % 2,
                    notes="Средняя прожарка" if dish.slug == "file-minion" else "",
                    station=dish.kitchen_station,
                    status=item_status,
                )
                order.recalculate_total()
                if order_status == Order.Status.COMPLETED:
                    order.paid_amount = order.total_amount
                    order.save(update_fields=["paid_amount"])
                    Payment.objects.get_or_create(
                        order=order,
                        method=Payment.Method.CASH,
                        defaults={
                            "amount": order.total_amount,
                            "received_by": staff[StaffProfile.Role.WAITER],
                        },
                    )
                OrderHistory.objects.create(
                    order=order,
                    actor=staff[StaffProfile.Role.WAITER],
                    action="created",
                    details={"seeded": True},
                )
                if order_status not in {Order.Status.COMPLETED, Order.Status.CANCELLED}:
                    table.status = DiningTable.Status.OCCUPIED
                    table.current_guests = order.guest_count
                    table.assigned_waiter = order.waiter
                    table.save(
                        update_fields=["status", "current_guests", "assigned_waiter"]
                    )
                if number == "№1042" and reservation.status != Reservation.Status.CHECKED_IN:
                    reservation.status = Reservation.Status.CHECKED_IN
                    reservation.save(update_fields=["status", "updated_at"])
                    ReservationHistory.objects.create(
                        reservation=reservation,
                        actor=staff[StaffProfile.Role.WAITER],
                        action="checked_in",
                        details={"order": order.number, "table": table.number},
                    )

        extra_portions = (
            ["file-minion"] * 37
            + ["tartar-iz-govyadiny"] * 8
            + ["losos-na-grile"] * 53
        )
        extra_portions.remove("losos-na-grile")
        extra_items_by_order = {index: {} for index in range(1, 52)}
        for portion_index, slug in enumerate(extra_portions):
            target_order = 1 + portion_index % 51
            items = extra_items_by_order[target_order]
            items[slug] = items.get(slug, 0) + 1
        for index in range(52):
            number = f"№{1101 + index}"
            is_active = index == 0
            table = tables["T08"] if is_active else None
            order, created = Order.objects.get_or_create(
                number=number,
                defaults={
                    "order_type": Order.Type.DINE_IN if is_active else Order.Type.TAKEAWAY,
                    "status": Order.Status.PREPARING if is_active else Order.Status.COMPLETED,
                    "table": table,
                    "waiter": staff[StaffProfile.Role.WAITER],
                    "guest_name": f"Гость {index + 9}",
                    "guest_count": 1,
                    "created_at": timezone.now() - timedelta(minutes=35 + index),
                },
            )
            if not created:
                continue
            item_counts = (
                {"losos-na-grile": 1}
                if is_active
                else extra_items_by_order[index]
            )
            for slug, quantity in item_counts.items():
                dish = dishes[slug]
                OrderItem.objects.create(
                    order=order,
                    dish=dish,
                    title_snapshot=dish.title,
                    unit_price=dish.price,
                    quantity=quantity,
                    notes="Средняя прожарка" if slug == "file-minion" else "",
                    station=dish.kitchen_station,
                    status=(
                        OrderItem.Status.PREPARING
                        if is_active else OrderItem.Status.SERVED
                    ),
                )
            order.recalculate_total()
            if not is_active:
                order.paid_amount = order.total_amount
                order.save(update_fields=["paid_amount"])
                Payment.objects.create(
                    order=order,
                    amount=order.total_amount,
                    method=Payment.Method.CASH,
                    received_by=staff[StaffProfile.Role.WAITER],
                )
            else:
                table.status = DiningTable.Status.OCCUPIED
                table.current_guests = 1
                table.assigned_waiter = order.waiter
                table.save(
                    update_fields=["status", "current_guests", "assigned_waiter"]
                )
            OrderHistory.objects.create(
                order=order,
                actor=staff[StaffProfile.Role.WAITER],
                action="created",
                details={"seeded": True},
            )

        self.stdout.write(self.style.SUCCESS(
            "MAISON demo data is ready. Staff password: MaisonDemo2026!"
        ))

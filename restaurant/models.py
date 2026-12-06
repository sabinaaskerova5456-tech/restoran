from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone


class StaffProfile(models.Model):
    class Role(models.TextChoices):
        ADMIN = "admin", "Администратор"
        WAITER = "waiter", "Официант"
        KITCHEN = "kitchen", "Кухня"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_profile"
    )
    role = models.CharField(max_length=16, choices=Role.choices, default=Role.WAITER)
    phone = models.CharField(max_length=32, blank=True)

    def __str__(self) -> str:
        return f"{self.user.get_full_name() or self.user.email} ({self.role})"


class Shift(models.Model):
    name = models.CharField(max_length=80)
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField(null=True, blank=True)
    staff = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="restaurant_shifts"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-starts_at"]


class Category(models.Model):
    title = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True)
    description = models.CharField(max_length=255, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "title"]
        verbose_name_plural = "categories"

    def __str__(self) -> str:
        return self.title


class Dish(models.Model):
    class Station(models.TextChoices):
        HOT = "hot", "Горячий цех"
        COLD = "cold", "Холодный цех"

    category = models.ForeignKey(
        Category, on_delete=models.PROTECT, related_name="dishes"
    )
    title = models.CharField(max_length=160)
    slug = models.SlugField(unique=True)
    description = models.TextField(blank=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    badge = models.CharField(max_length=80, blank=True)
    allergens_and_composition = models.TextField(blank=True)
    kitchen_station = models.CharField(
        max_length=8, choices=Station.choices, default=Station.HOT
    )
    is_featured = models.BooleanField(default=False)
    is_available = models.BooleanField(default=True)
    image_url = models.URLField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["category__sort_order", "title"]

    def __str__(self) -> str:
        return self.title


class DiningTable(models.Model):
    class Status(models.TextChoices):
        FREE = "free", "Свободен"
        OCCUPIED = "occupied", "Занят"
        RESERVED = "reserved", "Забронирован"

    number = models.CharField(max_length=8, unique=True)
    area = models.CharField(max_length=80, default="Основной зал")
    capacity = models.PositiveSmallIntegerField(default=2)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.FREE
    )
    current_guests = models.PositiveSmallIntegerField(default=0)
    assigned_waiter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_tables",
    )

    class Meta:
        ordering = ["number"]

    def __str__(self) -> str:
        return self.number


class Reservation(models.Model):
    class Status(models.TextChoices):
        AWAITING = "awaiting_confirmation", "Ожидает подтверждения"
        CONFIRMED = "confirmed", "Подтверждено"
        CHECKED_IN = "checked_in", "Гость пришёл"
        COMPLETED = "completed", "Завершено"
        CANCELLED = "cancelled", "Отменено"

    class Source(models.TextChoices):
        PHONE = "phone", "По телефону"
        WEBSITE = "website", "Сайт"
        WALK_IN = "walk_in", "В зале"
        SOCIAL = "social", "Социальные сети"

    code = models.CharField(max_length=16, unique=True, blank=True)
    guest_name = models.CharField(max_length=160)
    guest_phone = models.CharField(max_length=32)
    guest_email = models.EmailField(blank=True)
    date = models.DateField()
    time = models.TimeField()
    duration_minutes = models.PositiveSmallIntegerField(default=120)
    guests_count = models.PositiveSmallIntegerField()
    source = models.CharField(max_length=16, choices=Source.choices, default=Source.PHONE)
    status = models.CharField(
        max_length=24, choices=Status.choices, default=Status.AWAITING
    )
    table = models.ForeignKey(
        DiningTable, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="reservations",
    )
    guest_notes = models.TextField(blank=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="managed_reservations",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="created_reservations",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["date", "time", "id"]
        indexes = [models.Index(fields=["date", "status"])]

    def save(self, *args, **kwargs):
        creating = self.pk is None
        super().save(*args, **kwargs)
        if creating and not self.code:
            self.code = f"Б-{self.pk:03d}"
            super().save(update_fields=["code"])

    def __str__(self) -> str:
        return self.code or f"Б-{self.pk:03d}"


class ReservationHistory(models.Model):
    reservation = models.ForeignKey(
        Reservation, on_delete=models.CASCADE, related_name="history"
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    action = models.CharField(max_length=80)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class Order(models.Model):
    class Type(models.TextChoices):
        DINE_IN = "dine_in", "В зале"
        TAKEAWAY = "takeaway", "С собой"
        DELIVERY = "delivery", "Доставка"

    class Status(models.TextChoices):
        NEW = "new", "Новый"
        PREPARING = "preparing", "Готовится"
        READY = "ready", "Готов"
        SERVED = "served", "Подан"
        COMPLETED = "completed", "Завершён"
        CANCELLED = "cancelled", "Отменён"

    number = models.CharField(max_length=16, unique=True, blank=True)
    order_type = models.CharField(max_length=12, choices=Type.choices, default=Type.DINE_IN)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    table = models.ForeignKey(
        DiningTable, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="orders",
    )
    reservation = models.ForeignKey(
        Reservation, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="orders",
    )
    waiter = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="waiter_orders",
    )
    guest_name = models.CharField(max_length=160, blank=True)
    guest_count = models.PositiveSmallIntegerField(default=1)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    paid_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0"))
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    @property
    def balance(self) -> Decimal:
        return max(self.total_amount - self.paid_amount, Decimal("0"))

    def save(self, *args, **kwargs):
        creating = self.pk is None
        super().save(*args, **kwargs)
        if creating and not self.number:
            self.number = f"№{1000 + self.pk}"
            super().save(update_fields=["number"])

    def recalculate_total(self) -> None:
        total = sum(
            (item.unit_price * item.quantity for item in self.items.all()),
            Decimal("0"),
        )
        self.total_amount = total
        self.save(update_fields=["total_amount", "updated_at"])

    def __str__(self) -> str:
        return self.number or f"№{1000 + self.pk}"


class OrderItem(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "Новый"
        PREPARING = "preparing", "Готовится"
        READY = "ready", "Готов"
        SERVED = "served", "Подан"

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    dish = models.ForeignKey(Dish, on_delete=models.PROTECT, related_name="order_items")
    title_snapshot = models.CharField(max_length=160)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    quantity = models.PositiveSmallIntegerField(default=1)
    notes = models.TextField(blank=True)
    station = models.CharField(max_length=8, choices=Dish.Station.choices)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.NEW)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def line_total(self) -> Decimal:
        return self.unit_price * self.quantity


class OrderHistory(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="history")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    action = models.CharField(max_length=80)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]


class Payment(models.Model):
    class Method(models.TextChoices):
        CASH = "cash", "Наличные"
        CARD = "card", "Карта"
        MOBILE = "mobile", "Мобильный платёж"

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method = models.CharField(max_length=12, choices=Method.choices)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)

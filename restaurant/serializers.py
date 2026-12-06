from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field

from .models import (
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


class StaffProfileSerializer(serializers.Serializer):
    id = serializers.IntegerField(source="user.id")
    email = serializers.EmailField(source="user.email")
    full_name = serializers.SerializerMethodField()
    role = serializers.CharField()
    phone = serializers.CharField()
    current_shift = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField())
    def get_full_name(self, profile):
        return profile.user.get_full_name()

    @extend_schema_field(serializers.JSONField(allow_null=True))
    def get_current_shift(self, profile):
        shift = (
            Shift.objects.filter(is_active=True, staff=profile.user)
            .order_by("-starts_at")
            .first()
        )
        if not shift:
            return None
        return {
            "id": shift.id,
            "name": shift.name,
            "starts_at": shift.starts_at,
            "ends_at": shift.ends_at,
        }


class CategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Category
        fields = ["id", "title", "slug", "description", "sort_order", "is_active"]


class DishSerializer(serializers.ModelSerializer):
    category_title = serializers.CharField(source="category.title", read_only=True)

    class Meta:
        model = Dish
        fields = [
            "id", "category", "category_title", "title", "slug", "description",
            "price", "badge", "allergens_and_composition", "kitchen_station",
            "is_featured", "is_available", "image_url",
        ]


class ReservationHistorySerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = ReservationHistory
        fields = ["id", "action", "details", "actor_name", "created_at"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_actor_name(self, item):
        if not item.actor:
            return None
        return item.actor.get_full_name() or item.actor.email


class ReservationSerializer(serializers.ModelSerializer):
    table_number = serializers.CharField(source="table.number", read_only=True, default=None)
    assigned_to_name = serializers.SerializerMethodField()

    class Meta:
        model = Reservation
        fields = [
            "id", "code", "guest_name", "guest_phone", "guest_email", "date", "time",
            "duration_minutes", "guests_count", "source", "status", "table",
            "table_number", "guest_notes", "assigned_to", "assigned_to_name",
            "created_at", "updated_at",
        ]
        read_only_fields = ["id", "code", "created_at", "updated_at"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_assigned_to_name(self, reservation):
        if not reservation.assigned_to:
            return None
        return reservation.assigned_to.get_full_name() or reservation.assigned_to.email

    def validate(self, attrs):
        guests = attrs.get("guests_count", getattr(self.instance, "guests_count", None))
        if guests is not None and guests < 1:
            raise serializers.ValidationError({"guests_count": "Must be at least one."})
        duration = attrs.get(
            "duration_minutes", getattr(self.instance, "duration_minutes", None)
        )
        if duration is not None and duration < 1:
            raise serializers.ValidationError({"duration_minutes": "Must be positive."})
        return attrs


class ReservationDetailSerializer(ReservationSerializer):
    history = ReservationHistorySerializer(many=True, read_only=True)
    previous_visits = serializers.SerializerMethodField()

    class Meta(ReservationSerializer.Meta):
        fields = ReservationSerializer.Meta.fields + ["history", "previous_visits"]

    @extend_schema_field(serializers.ListField(child=serializers.JSONField()))
    def get_previous_visits(self, reservation):
        previous = Reservation.objects.filter(
            guest_phone=reservation.guest_phone,
            status=Reservation.Status.COMPLETED,
        ).exclude(pk=reservation.pk).order_by("-date", "-time")[:10]
        return [
            {
                "code": item.code,
                "date": item.date,
                "guests_count": item.guests_count,
            }
            for item in previous
        ]


class OrderItemSerializer(serializers.ModelSerializer):
    dish_id = serializers.IntegerField(source="dish.id", read_only=True)
    line_total = serializers.DecimalField(
        max_digits=12, decimal_places=2, read_only=True
    )

    class Meta:
        model = OrderItem
        fields = [
            "id", "dish_id", "title_snapshot", "unit_price", "quantity",
            "line_total", "notes", "station", "status", "created_at", "updated_at",
        ]


class OrderHistorySerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = OrderHistory
        fields = ["id", "action", "details", "actor_name", "created_at"]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_actor_name(self, item):
        if not item.actor:
            return None
        return item.actor.get_full_name() or item.actor.email


class PaymentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Payment
        fields = ["id", "amount", "method", "created_at"]


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(many=True, read_only=True)
    table_number = serializers.CharField(source="table.number", read_only=True, default=None)
    waiter_name = serializers.SerializerMethodField()
    balance = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    payments = PaymentSerializer(many=True, read_only=True)

    class Meta:
        model = Order
        fields = [
            "id", "number", "order_type", "status", "table", "table_number",
            "reservation", "waiter", "waiter_name", "guest_name", "guest_count",
            "items", "total_amount", "paid_amount", "balance", "comment", "payments",
            "created_at", "updated_at",
        ]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_waiter_name(self, order):
        if not order.waiter:
            return None
        return order.waiter.get_full_name() or order.waiter.email


class OrderDetailSerializer(OrderSerializer):
    history = OrderHistorySerializer(many=True, read_only=True)

    class Meta(OrderSerializer.Meta):
        fields = OrderSerializer.Meta.fields + ["history"]


class DiningTableSerializer(serializers.ModelSerializer):
    assigned_waiter_name = serializers.SerializerMethodField()
    active_reservation = serializers.SerializerMethodField()
    active_order = serializers.SerializerMethodField()

    class Meta:
        model = DiningTable
        fields = [
            "id", "number", "area", "capacity", "status", "current_guests",
            "assigned_waiter", "assigned_waiter_name", "active_reservation",
            "active_order",
        ]

    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_assigned_waiter_name(self, table):
        if not table.assigned_waiter:
            return None
        return table.assigned_waiter.get_full_name() or table.assigned_waiter.email

    @extend_schema_field(serializers.JSONField(allow_null=True))
    def get_active_reservation(self, table):
        reservation = (
            table.reservations.filter(
                status__in=[Reservation.Status.AWAITING, Reservation.Status.CONFIRMED,
                            Reservation.Status.CHECKED_IN]
            ).order_by("date", "time").first()
        )
        if not reservation:
            return None
        return {
            "id": reservation.id,
            "code": reservation.code,
            "guest_name": reservation.guest_name,
            "guests_count": reservation.guests_count,
            "date": reservation.date,
            "time": reservation.time,
            "status": reservation.status,
        }

    @extend_schema_field(serializers.JSONField(allow_null=True))
    def get_active_order(self, table):
        order = (
            table.orders.exclude(
                status__in=[Order.Status.COMPLETED, Order.Status.CANCELLED]
            ).order_by("-created_at").first()
        )
        if not order:
            return None
        return {
            "id": order.id,
            "number": order.number,
            "status": order.status,
            "total_amount": order.total_amount,
        }


class OrderItemInputSerializer(serializers.Serializer):
    dish_id = serializers.PrimaryKeyRelatedField(
        source="dish", queryset=Dish.objects.filter(is_available=True)
    )
    quantity = serializers.IntegerField(min_value=1, max_value=99)
    notes = serializers.CharField(required=False, allow_blank=True)


class OrderCreateSerializer(serializers.Serializer):
    order_type = serializers.ChoiceField(choices=Order.Type.choices)
    table = serializers.PrimaryKeyRelatedField(
        queryset=DiningTable.objects.all(), required=False, allow_null=True
    )
    reservation = serializers.PrimaryKeyRelatedField(
        queryset=Reservation.objects.all(), required=False, allow_null=True
    )
    guest_name = serializers.CharField(required=False, allow_blank=True, max_length=160)
    guest_count = serializers.IntegerField(min_value=1, max_value=99, default=1)
    items = OrderItemInputSerializer(many=True, allow_empty=False)
    comment = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        if attrs["order_type"] == Order.Type.DINE_IN and not attrs.get("table"):
            raise serializers.ValidationError(
                {"table": "A table is required for dine-in orders."}
            )
        if attrs["order_type"] != Order.Type.DINE_IN and attrs.get("table"):
            raise serializers.ValidationError(
                {"table": "Only dine-in orders may be assigned to a table."}
            )
        table = attrs.get("table")
        if table and attrs["guest_count"] > table.capacity:
            raise serializers.ValidationError(
                {"guest_count": "Guest count exceeds table capacity."}
            )
        reservation = attrs.get("reservation")
        if reservation and (
            attrs["order_type"] != Order.Type.DINE_IN
            or not table
            or reservation.table_id != table.id
        ):
            raise serializers.ValidationError(
                {"reservation": "Reservation must be assigned to this dine-in table."}
            )
        return attrs


class AddOrderItemsSerializer(serializers.Serializer):
    items = OrderItemInputSerializer(many=True, allow_empty=False)


class PayOrderSerializer(serializers.Serializer):
    amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal("0.01"), required=False
    )
    method = serializers.ChoiceField(choices=Payment.Method.choices)


class AssignGuestSerializer(serializers.Serializer):
    reservation_id = serializers.PrimaryKeyRelatedField(
        source="reservation", queryset=Reservation.objects.all(),
        required=False, allow_null=True,
    )
    guest_name = serializers.CharField(required=False, allow_blank=True, max_length=160)
    guests_count = serializers.IntegerField(min_value=1, max_value=99, default=1)


class HealthResponseSerializer(serializers.Serializer):
    status = serializers.CharField()


class MessageResponseSerializer(serializers.Serializer):
    detail = serializers.CharField()


class LoginResponseSerializer(serializers.Serializer):
    access = serializers.CharField()
    refresh = serializers.CharField()
    profile = StaffProfileSerializer()


class ReservationListSummarySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    nearest_time = serializers.TimeField(allow_null=True)
    awaiting_confirmation = serializers.IntegerField()


class ReservationListResponseSerializer(serializers.Serializer):
    summary = ReservationListSummarySerializer()
    results = ReservationSerializer(many=True)


class OrderListSummarySerializer(serializers.Serializer):
    active = serializers.IntegerField()
    new = serializers.IntegerField()
    preparing = serializers.IntegerField()
    ready = serializers.IntegerField()


class OrderListResponseSerializer(serializers.Serializer):
    summary = OrderListSummarySerializer()
    results = OrderSerializer(many=True)


class TransferTableSerializer(serializers.Serializer):
    table_id = serializers.IntegerField(min_value=1)


class CommentSerializer(serializers.Serializer):
    comment = serializers.CharField()


class ReadyItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    dish = serializers.CharField()
    order = serializers.CharField()


class WaiterTableSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    number = serializers.CharField()
    area = serializers.CharField()
    capacity = serializers.IntegerField()
    status = serializers.CharField()
    current_guests = serializers.IntegerField()
    assigned_waiter = serializers.IntegerField(allow_null=True)
    assigned_waiter_name = serializers.CharField(allow_null=True)
    active_reservation = serializers.JSONField(allow_null=True)
    active_order = serializers.JSONField(allow_null=True)
    active_orders = OrderSerializer(many=True)
    ready_items = ReadyItemSerializer(many=True)


class WaiterTablesSummarySerializer(serializers.Serializer):
    tables = serializers.IntegerField()
    active_orders = serializers.IntegerField()
    ready_items = serializers.IntegerField()


class WaiterTablesResponseSerializer(serializers.Serializer):
    summary = WaiterTablesSummarySerializer()
    results = WaiterTableSerializer(many=True)


class KitchenQueueItemSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    order_id = serializers.IntegerField()
    order_number = serializers.CharField()
    table = serializers.CharField(allow_null=True)
    dish = serializers.CharField()
    quantity = serializers.IntegerField()
    station = serializers.ChoiceField(choices=Dish.Station.choices)
    notes = serializers.CharField()
    status = serializers.CharField()
    elapsed_minutes = serializers.IntegerField()
    created_at = serializers.DateTimeField()


class KitchenQueueResponseSerializer(serializers.Serializer):
    station = serializers.CharField()
    new = KitchenQueueItemSerializer(many=True)
    preparing = KitchenQueueItemSerializer(many=True)
    ready = KitchenQueueItemSerializer(many=True)


class ShiftSummarySerializer(serializers.Serializer):
    id = serializers.IntegerField(allow_null=True)
    name = serializers.CharField()
    starts_at = serializers.DateTimeField(allow_null=True)
    ends_at = serializers.DateTimeField(allow_null=True)


class ShiftKpisSerializer(serializers.Serializer):
    revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    orders = serializers.IntegerField()
    guests = serializers.IntegerField()
    reservations = serializers.IntegerField()
    average_check = serializers.DecimalField(max_digits=12, decimal_places=2)
    tables_occupied = serializers.IntegerField()
    tables_total = serializers.IntegerField()


class TableOccupancySerializer(serializers.Serializer):
    total = serializers.IntegerField()
    occupied = serializers.IntegerField()
    reserved = serializers.IntegerField()
    free = serializers.IntegerField()


class UpcomingReservationsSerializer(serializers.Serializer):
    nearest_time = serializers.TimeField(allow_null=True)
    awaiting_confirmation = serializers.IntegerField()
    results = ReservationSerializer(many=True)


class QuickStatsSerializer(serializers.Serializer):
    new_orders = serializers.IntegerField()
    preparing_orders = serializers.IntegerField()
    ready_orders = serializers.IntegerField()


class ShiftOverviewResponseSerializer(serializers.Serializer):
    shift = ShiftSummarySerializer()
    kpis = ShiftKpisSerializer()
    table_occupancy = TableOccupancySerializer()
    upcoming_reservations = UpcomingReservationsSerializer()
    active_orders = OrderSerializer(many=True)
    quick_stats = QuickStatsSerializer()


class AnalyticsPeriodSerializer(serializers.Serializer):
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class AnalyticsChannelSerializer(serializers.Serializer):
    order_type = serializers.ChoiceField(choices=Order.Type.choices)
    label = serializers.CharField()
    orders = serializers.IntegerField()
    revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    share_percent = serializers.DecimalField(max_digits=7, decimal_places=2)


class AnalyticsSeriesItemSerializer(serializers.Serializer):
    date = serializers.CharField()
    revenue = serializers.DecimalField(max_digits=12, decimal_places=2)


class PopularDishSerializer(serializers.Serializer):
    dish_id = serializers.IntegerField()
    title = serializers.CharField()
    quantity = serializers.IntegerField()
    revenue = serializers.DecimalField(max_digits=12, decimal_places=2)


class AnalyticsComparisonSerializer(serializers.Serializer):
    previous_start_date = serializers.DateField()
    previous_end_date = serializers.DateField()
    previous_revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    revenue_change_percent = serializers.DecimalField(
        max_digits=7, decimal_places=2, allow_null=True
    )


class AnalyticsReportResponseSerializer(serializers.Serializer):
    period = AnalyticsPeriodSerializer()
    revenue = serializers.DecimalField(max_digits=12, decimal_places=2)
    time_series = AnalyticsSeriesItemSerializer(many=True)
    channels = AnalyticsChannelSerializer(many=True)
    popular_dishes = PopularDishSerializer(many=True)
    comparison = AnalyticsComparisonSerializer()

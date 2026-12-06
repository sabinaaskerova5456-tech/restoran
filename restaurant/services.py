from django.db import transaction

from .models import (
    DiningTable,
    Order,
    OrderHistory,
    OrderItem,
    Reservation,
    ReservationHistory,
)


def record_reservation_event(reservation, actor, action, details=None) -> None:
    ReservationHistory.objects.create(
        reservation=reservation, actor=actor, action=action, details=details or {}
    )


def record_order_event(order, actor, action, details=None) -> None:
    OrderHistory.objects.create(
        order=order, actor=actor, action=action, details=details or {}
    )


@transaction.atomic
def release_table_if_clear(table: DiningTable) -> None:
    active_orders = table.orders.exclude(
        status__in=[Order.Status.COMPLETED, Order.Status.CANCELLED]
    )
    if not active_orders.exists():
        table.status = DiningTable.Status.FREE
        table.current_guests = 0
        table.assigned_waiter = None
        table.save(update_fields=["status", "current_guests", "assigned_waiter"])


def refresh_order_status(order: Order) -> None:
    item_statuses = list(order.items.values_list("status", flat=True))
    if item_statuses and all(status == OrderItem.Status.READY for status in item_statuses):
        order.status = Order.Status.READY
    elif any(status == OrderItem.Status.PREPARING for status in item_statuses):
        order.status = Order.Status.PREPARING
    elif item_statuses and all(status == OrderItem.Status.SERVED for status in item_statuses):
        order.status = Order.Status.SERVED
    order.save(update_fields=["status", "updated_at"])

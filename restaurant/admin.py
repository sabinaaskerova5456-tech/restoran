from django.contrib import admin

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


@admin.register(StaffProfile)
class StaffProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "role", "phone"]
    list_filter = ["role"]
    search_fields = ["user__email", "user__first_name", "user__last_name"]


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["title", "slug", "sort_order", "is_active"]
    prepopulated_fields = {"slug": ("title",)}


@admin.register(Dish)
class DishAdmin(admin.ModelAdmin):
    list_display = ["title", "category", "price", "kitchen_station", "is_available"]
    list_filter = ["category", "kitchen_station", "is_available", "is_featured"]
    search_fields = ["title", "description"]
    prepopulated_fields = {"slug": ("title",)}


@admin.register(DiningTable)
class DiningTableAdmin(admin.ModelAdmin):
    list_display = ["number", "area", "capacity", "status", "assigned_waiter"]
    list_filter = ["area", "status"]


class ReservationHistoryInline(admin.TabularInline):
    model = ReservationHistory
    extra = 0
    readonly_fields = ["actor", "action", "details", "created_at"]


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ["code", "guest_name", "date", "time", "guests_count", "status", "table"]
    list_filter = ["date", "status", "source"]
    search_fields = ["code", "guest_name", "guest_phone"]
    inlines = [ReservationHistoryInline]


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ["title_snapshot", "unit_price", "station", "created_at"]


class OrderHistoryInline(admin.TabularInline):
    model = OrderHistory
    extra = 0
    readonly_fields = ["actor", "action", "details", "created_at"]


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["number", "order_type", "status", "table", "waiter", "total_amount"]
    list_filter = ["status", "order_type", "created_at"]
    search_fields = ["number", "guest_name"]
    inlines = [OrderItemInline, OrderHistoryInline]


admin.site.register(Shift)
admin.site.register(Payment)

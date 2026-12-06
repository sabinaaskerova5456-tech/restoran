from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AnalyticsReportView,
    AssignGuestView,
    CategoryViewSet,
    DishViewSet,
    ForgotPasswordView,
    HealthView,
    KitchenQueueView,
    LoginView,
    MarkServedView,
    MeView,
    MyTablesView,
    OrderViewSet,
    ReadyKitchenOrderView,
    RefreshView,
    ReleaseTableView,
    ReservationViewSet,
    ResetPasswordView,
    ShiftOverviewView,
    StartKitchenOrderView,
    TableListView,
)

router = DefaultRouter()
router.register("menu/categories", CategoryViewSet, basename="menu-category")
router.register("menu/dishes", DishViewSet, basename="menu-dish")
router.register("reservations", ReservationViewSet, basename="reservation")

orders = OrderViewSet.as_view

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("auth/login/", LoginView.as_view(), name="login"),
    path("auth/refresh/", RefreshView.as_view(), name="token-refresh"),
    path("auth/me/", MeView.as_view(), name="me"),
    path("auth/forgot-password/", ForgotPasswordView.as_view(), name="forgot-password"),
    path("auth/reset-password/", ResetPasswordView.as_view(), name="reset-password"),
    path("tables/", TableListView.as_view(), name="table-list"),
    path("tables/<int:pk>/assign-guest/", AssignGuestView.as_view(), name="assign-guest"),
    path("tables/<int:pk>/release/", ReleaseTableView.as_view(), name="release-table"),
    path(
        "orders/",
        orders({"get": "list", "post": "create"}),
        name="order-list",
    ),
    path(
        "orders/<int:pk>/",
        orders({"get": "retrieve"}),
        name="order-detail",
    ),
    path(
        "orders/<int:pk>/add-items/",
        orders({"post": "add_items"}),
        name="order-add-items",
    ),
    path("orders/<int:pk>/pay/", orders({"post": "pay"}), name="order-pay"),
    path(
        "orders/<int:pk>/transfer-table/",
        orders({"patch": "transfer_table"}),
        name="order-transfer-table",
    ),
    path("orders/<int:pk>/comment/", orders({"post": "comment"}), name="order-comment"),
    path("waiter/my-tables/", MyTablesView.as_view(), name="waiter-my-tables"),
    path(
        "waiter/orders/<int:pk>/mark-served/",
        MarkServedView.as_view(),
        name="waiter-mark-served",
    ),
    path("kitchen/queue/", KitchenQueueView.as_view(), name="kitchen-queue"),
    path(
        "kitchen/orders/<int:pk>/start/",
        StartKitchenOrderView.as_view(),
        name="kitchen-order-start",
    ),
    path(
        "kitchen/orders/<int:pk>/ready/",
        ReadyKitchenOrderView.as_view(),
        name="kitchen-order-ready",
    ),
    path("analytics/shift-overview/", ShiftOverviewView.as_view(), name="shift-overview"),
    path("analytics/report/", AnalyticsReportView.as_view(), name="analytics-report"),
    path("", include(router.urls)),
]

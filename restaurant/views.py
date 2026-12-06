from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status, viewsets
from rest_framework.generics import GenericAPIView
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated, SAFE_METHODS
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenRefreshView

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
from .permissions import IsAdmin, IsAdminOrKitchen, IsAdminOrWaiter
from .serializers import (
    AddOrderItemsSerializer,
    AnalyticsReportResponseSerializer,
    AssignGuestSerializer,
    CategorySerializer,
    CommentSerializer,
    DiningTableSerializer,
    DishSerializer,
    HealthResponseSerializer,
    KitchenQueueResponseSerializer,
    LoginResponseSerializer,
    MessageResponseSerializer,
    OrderCreateSerializer,
    OrderDetailSerializer,
    OrderListResponseSerializer,
    OrderSerializer,
    PayOrderSerializer,
    ReservationListResponseSerializer,
    ReservationDetailSerializer,
    ReservationSerializer,
    ShiftOverviewResponseSerializer,
    StaffProfileSerializer,
    TransferTableSerializer,
    WaiterTablesResponseSerializer,
)
from .services import (
    record_order_event,
    record_reservation_event,
    refresh_order_status,
    release_table_if_clear,
)

User = get_user_model()
ACTIVE_ORDER_STATUSES = [
    Order.Status.NEW,
    Order.Status.PREPARING,
    Order.Status.READY,
    Order.Status.SERVED,
]


def _profile(user):
    try:
        return user.staff_profile
    except StaffProfile.DoesNotExist:
        return None


def _reservation_data(reservation, detail=False):
    serializer = ReservationDetailSerializer if detail else ReservationSerializer
    return serializer(reservation).data


def _order_data(order, detail=False):
    serializer = OrderDetailSerializer if detail else OrderSerializer
    return serializer(order).data


@extend_schema(tags=["Health"], auth=[], responses=HealthResponseSerializer)
class HealthView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        return Response({"status": "ok"})


class EmailTokenSerializer(TokenObtainPairSerializer):
    username_field = "email"

    def validate(self, attrs):
        email = attrs.get("email", "").strip().lower()
        candidate = User.objects.filter(email__iexact=email, is_active=True).first()
        user = authenticate(
            request=self.context.get("request"),
            username=candidate.get_username() if candidate else email,
            password=attrs.get("password"),
        )
        if not user or not user.is_active:
            raise DRFValidationError({"detail": "Invalid email or password."})
        profile = _profile(user)
        if not profile:
            raise DRFValidationError({"detail": "Staff profile is not configured."})
        from rest_framework_simplejwt.tokens import RefreshToken

        refresh = RefreshToken.for_user(user)
        return {
            "refresh": str(refresh),
            "access": str(refresh.access_token),
            "profile": StaffProfileSerializer(profile).data,
        }


@extend_schema(
    tags=["Authentication"],
    request={
        "application/json": {
            "type": "object",
            "required": ["email", "password"],
            "properties": {
                "email": {"type": "string", "format": "email"},
                "password": {"type": "string", "format": "password"},
            },
            "example": {"email": "waiter@maison.kg", "password": "MaisonDemo2026!"},
        }
    },
    responses={200: LoginResponseSerializer},
)
class LoginView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = EmailTokenSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


@extend_schema(tags=["Authentication"], responses=StaffProfileSerializer)
class MeView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile = _profile(request.user)
        if not profile:
            return Response(
                {"detail": "Staff profile is not configured."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(StaffProfileSerializer(profile).data)


@extend_schema(
    tags=["Authentication"],
    request={"application/json": {
        "type": "object",
        "required": ["email"],
        "properties": {"email": {"type": "string", "format": "email"}},
        "example": {"email": "waiter@maison.kg"},
    }},
    responses={200: MessageResponseSerializer},
)
class ForgotPasswordView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        email = str(request.data.get("email", "")).strip().lower()
        generic_response = {
            "detail": "If an account exists for this email, reset instructions have been sent."
        }
        if email:
            user = User.objects.filter(email__iexact=email, is_active=True).first()
            if user:
                uid = urlsafe_base64_encode(force_bytes(user.pk))
                token = default_token_generator.make_token(user)
                base_url = settings.FRONTEND_URL.rstrip("/") or request.build_absolute_uri("/").rstrip("/")
                reset_url = (
                    f"{base_url}/reset-password/?uid={uid}&token={token}"
                )
                send_mail(
                    "MAISON password reset",
                    f"Use this link to reset your password: {reset_url}",
                    None,
                    [user.email],
                    fail_silently=False,
                )
        return Response(generic_response)


@extend_schema(
    tags=["Authentication"],
    request={"application/json": {
        "type": "object",
        "required": ["uid", "token", "new_password"],
        "properties": {
            "uid": {"type": "string"}, "token": {"type": "string"},
            "new_password": {"type": "string", "format": "password"},
        },
        "example": {"uid": "MQ", "token": "reset-token", "new_password": "NewSecret!2026"},
    }},
    responses={200: MessageResponseSerializer},
)
class ResetPasswordView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        uid = request.data.get("uid", "")
        token = request.data.get("token", "")
        password = request.data.get("new_password", "")
        try:
            user_id = force_str(urlsafe_base64_decode(uid))
            user = User.objects.get(pk=user_id, is_active=True)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return Response(
                {"detail": "Invalid or expired reset token."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not default_token_generator.check_token(user, token):
            return Response(
                {"detail": "Invalid or expired reset token."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            validate_password(password, user)
        except ValidationError as exc:
            return Response(
                {"new_password": list(exc.messages)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        user.set_password(password)
        user.save(update_fields=["password"])
        return Response({"detail": "Password has been reset."})


@extend_schema(tags=["Authentication"])
class RefreshView(TokenRefreshView):
    permission_classes = [AllowAny]
    authentication_classes = []


class PublicReadAdminWriteViewSet(viewsets.ModelViewSet):
    def get_permissions(self):
        if self.request.method in SAFE_METHODS:
            return [AllowAny()]
        return [IsAdmin()]


@extend_schema(tags=["Menu"])
class CategoryViewSet(PublicReadAdminWriteViewSet):
    serializer_class = CategorySerializer
    lookup_field = "slug"

    def get_queryset(self):
        queryset = Category.objects.all()
        if self.request.method in SAFE_METHODS:
            queryset = queryset.filter(is_active=True)
        return queryset

    @extend_schema(tags=["Menu"], auth=[])
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(tags=["Menu"], auth=[])
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)


@extend_schema(tags=["Menu"])
class DishViewSet(PublicReadAdminWriteViewSet):
    serializer_class = DishSerializer

    def get_queryset(self):
        queryset = Dish.objects.select_related("category")
        if self.request.method in SAFE_METHODS:
            queryset = queryset.filter(is_available=True, category__is_active=True)
        category = self.request.query_params.get("category")
        if category:
            queryset = queryset.filter(
                Q(category__slug=category) | Q(category_id=category)
            )
        featured = self.request.query_params.get("featured")
        if featured is not None:
            queryset = queryset.filter(is_featured=featured.lower() in {"1", "true", "yes"})
        return queryset

    @extend_schema(tags=["Menu"], auth=[])
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(tags=["Menu"], auth=[])
    def retrieve(self, request, *args, **kwargs):
        return super().retrieve(request, *args, **kwargs)


def _validate_reservation_table(reservation, table):
    if not table:
        return
    if reservation.guests_count > table.capacity:
        raise DRFValidationError({"table": "Guest count exceeds table capacity."})
    active_statuses = [
        Reservation.Status.AWAITING,
        Reservation.Status.CONFIRMED,
        Reservation.Status.CHECKED_IN,
    ]
    if (
        reservation.date == timezone.localdate()
        and table.status == DiningTable.Status.OCCUPIED
        and reservation.status != Reservation.Status.CHECKED_IN
    ):
        raise DRFValidationError({"table": "This table is occupied today."})
    start = datetime.combine(reservation.date, reservation.time)
    end = start + timedelta(minutes=reservation.duration_minutes)
    conflicts = Reservation.objects.filter(
        table=table, date=reservation.date, status__in=active_statuses
    ).exclude(pk=reservation.pk)
    for existing in conflicts.only("time", "duration_minutes"):
        existing_start = datetime.combine(existing.date, existing.time)
        existing_end = existing_start + timedelta(minutes=existing.duration_minutes)
        if start < existing_end and end > existing_start:
            raise DRFValidationError({"table": "This table is already reserved at that time."})


class ReservationViewSet(viewsets.ModelViewSet):
    serializer_class = ReservationSerializer
    http_method_names = ["get", "post", "patch", "put", "delete", "head", "options"]

    def get_permissions(self):
        if self.action == "create":
            return [AllowAny()]
        if self.action in {"list", "retrieve"}:
            return [IsAdminOrWaiter()]
        return [IsAdminOrWaiter()]

    def get_queryset(self):
        return Reservation.objects.select_related("table", "assigned_to").prefetch_related(
            "history"
        )

    @extend_schema(
        tags=["Reservations"],
        operation_id="reservations_list",
        responses=ReservationListResponseSerializer,
    )
    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        date_filter = request.query_params.get("date")
        if date_filter:
            try:
                selected_date = date.fromisoformat(date_filter)
            except ValueError:
                raise DRFValidationError({"date": "Use YYYY-MM-DD."})
            queryset = queryset.filter(date=selected_date)
        reservation_status = request.query_params.get("status")
        if reservation_status:
            queryset = queryset.filter(status=reservation_status)
        search = request.query_params.get("search", "").strip()
        if search:
            queryset = queryset.filter(
                Q(guest_name__icontains=search)
                | Q(guest_phone__icontains=search)
                | Q(code__icontains=search)
            )
        selected_day = date_filter and date.fromisoformat(date_filter) or timezone.localdate()
        todays = Reservation.objects.filter(date=selected_day)
        nearest = todays.filter(
            status__in=[Reservation.Status.AWAITING, Reservation.Status.CONFIRMED]
        ).order_by("time").first()
        summary = {
            "total": todays.count(),
            "nearest_time": nearest.time if nearest else None,
            "awaiting_confirmation": todays.filter(
                status=Reservation.Status.AWAITING
            ).count(),
        }
        return Response({
            "summary": summary,
            "results": self.get_serializer(queryset, many=True).data,
        })

    @extend_schema(
        tags=["Reservations"],
        operation_id="reservations_retrieve",
        responses=ReservationDetailSerializer,
    )
    def retrieve(self, request, *args, **kwargs):
        reservation = self.get_object()
        return Response(_reservation_data(reservation, detail=True))

    @extend_schema(
        tags=["Reservations"],
        operation_id="reservations_create",
        request=ReservationSerializer,
        responses={201: ReservationDetailSerializer},
        auth=[],
    )
    @transaction.atomic
    def create(self, request, *args, **kwargs):
        payload = request.data.copy()
        if not request.user.is_authenticated:
            payload.pop("status", None)
            payload.pop("assigned_to", None)
            payload["status"] = Reservation.Status.AWAITING
            payload["source"] = Reservation.Source.WEBSITE
        serializer = self.get_serializer(data=payload)
        serializer.is_valid(raise_exception=True)
        reservation = serializer.save(
            created_by=request.user if request.user.is_authenticated else None,
            assigned_to=request.user if request.user.is_authenticated else None,
        )
        if reservation.table_id:
            table = DiningTable.objects.select_for_update().get(pk=reservation.table_id)
            _validate_reservation_table(reservation, table)
            if (
                reservation.date == timezone.localdate()
                and reservation.status in {
                    Reservation.Status.AWAITING, Reservation.Status.CONFIRMED
                }
            ):
                table.status = DiningTable.Status.RESERVED
                table.save(update_fields=["status"])
        record_reservation_event(
            reservation, request.user if request.user.is_authenticated else None,
            "created", {"status": reservation.status, "source": reservation.source},
        )
        return Response(
            _reservation_data(reservation, detail=True), status=status.HTTP_201_CREATED
        )

    @extend_schema(
        tags=["Reservations"],
        operation_id="reservations_update",
        request=ReservationSerializer,
        responses=ReservationDetailSerializer,
    )
    @transaction.atomic
    def partial_update(self, request, *args, **kwargs):
        reservation = self.get_object()
        before = {
            "status": reservation.status,
            "table_id": reservation.table_id,
            "date": reservation.date.isoformat(),
            "time": reservation.time.isoformat(),
        }
        serializer = self.get_serializer(reservation, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        if updated.table_id and updated.status in {
            Reservation.Status.AWAITING,
            Reservation.Status.CONFIRMED,
            Reservation.Status.CHECKED_IN,
        }:
            table_for_booking = DiningTable.objects.select_for_update().get(pk=updated.table_id)
            _validate_reservation_table(updated, table_for_booking)
        old_booking_ended_today = (
            before["date"] == timezone.localdate().isoformat()
            and updated.date != timezone.localdate()
        )
        if before["table_id"] and (
            before["table_id"] != updated.table_id
            or old_booking_ended_today
            or updated.status in {Reservation.Status.CANCELLED, Reservation.Status.COMPLETED}
        ):
            old_table = DiningTable.objects.select_for_update().get(pk=before["table_id"])
            if old_table.status == DiningTable.Status.RESERVED:
                remaining_bookings = Reservation.objects.filter(
                    table=old_table,
                    date=timezone.localdate(),
                    status__in=[Reservation.Status.AWAITING, Reservation.Status.CONFIRMED],
                ).exclude(pk=updated.pk).exists()
                if not remaining_bookings:
                    old_table.status = DiningTable.Status.FREE
                    old_table.save(update_fields=["status"])
        if (
            updated.table_id
            and updated.date == timezone.localdate()
            and updated.status in {Reservation.Status.AWAITING, Reservation.Status.CONFIRMED}
        ):
            new_table = DiningTable.objects.select_for_update().get(pk=updated.table_id)
            new_table.status = DiningTable.Status.RESERVED
            new_table.save(update_fields=["status"])
        if updated.table_id and updated.status == Reservation.Status.CHECKED_IN:
            table = DiningTable.objects.select_for_update().get(pk=updated.table_id)
            table.status = DiningTable.Status.OCCUPIED
            table.current_guests = updated.guests_count
            table.assigned_waiter = updated.assigned_to or request.user
            table.save(update_fields=["status", "current_guests", "assigned_waiter"])
        record_reservation_event(
            updated, request.user, "updated",
            {"before": before, "after": {
                "status": updated.status, "table_id": updated.table_id,
                "date": updated.date.isoformat(), "time": updated.time.isoformat(),
            }},
        )
        return Response(_reservation_data(updated, detail=True))

    @extend_schema(
        tags=["Reservations"],
        operation_id="reservations_replace",
        request=ReservationSerializer,
        responses=ReservationDetailSerializer,
    )
    def update(self, request, *args, **kwargs):
        kwargs["partial"] = False
        return self.partial_update(request, *args, **kwargs)

    @extend_schema(
        tags=["Reservations"],
        operation_id="reservations_delete",
        responses={204: None},
    )
    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        reservation = self.get_object()
        if reservation.status != Reservation.Status.CANCELLED:
            before = reservation.status
            reservation.status = Reservation.Status.CANCELLED
            reservation.save(update_fields=["status", "updated_at"])
            record_reservation_event(
                reservation, request.user, "cancelled", {"previous_status": before}
            )
            if reservation.table_id:
                table = DiningTable.objects.select_for_update().get(pk=reservation.table_id)
                if table.status == DiningTable.Status.RESERVED and not Reservation.objects.filter(
                    table=table,
                    date=timezone.localdate(),
                    status__in=[
                        Reservation.Status.AWAITING,
                        Reservation.Status.CONFIRMED,
                    ],
                ).exclude(pk=reservation.pk).exists():
                    table.status = DiningTable.Status.FREE
                    table.save(update_fields=["status"])
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(
    tags=["Tables"],
    parameters=[OpenApiParameter("status", str, required=False)],
)
class TableListView(APIView):
    permission_classes = [IsAdminOrWaiter]

    @extend_schema(operation_id="tables_list", responses=DiningTableSerializer(many=True))
    def get(self, request):
        queryset = DiningTable.objects.select_related("assigned_waiter").prefetch_related(
            "orders", "reservations"
        )
        table_status = request.query_params.get("status")
        if table_status:
            queryset = queryset.filter(status=table_status)
        return Response(DiningTableSerializer(queryset, many=True).data)


@extend_schema(tags=["Tables"], request=AssignGuestSerializer)
class AssignGuestView(APIView):
    permission_classes = [IsAdminOrWaiter]

    @extend_schema(
        operation_id="tables_assign_guest",
        request=AssignGuestSerializer,
        responses=DiningTableSerializer,
    )
    @transaction.atomic
    def post(self, request, pk):
        table = DiningTable.objects.select_for_update().filter(pk=pk).first()
        if not table:
            return Response({"detail": "Table not found."}, status=status.HTTP_404_NOT_FOUND)
        if table.status == DiningTable.Status.OCCUPIED:
            return Response({"detail": "Table is already occupied."}, status=409)
        serializer = AssignGuestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reservation = serializer.validated_data.get("reservation")
        reserved_here = Reservation.objects.filter(
            table=table,
            date=timezone.localdate(),
            status__in=[Reservation.Status.AWAITING, Reservation.Status.CONFIRMED],
        ).first()
        if table.status == DiningTable.Status.RESERVED and (
            not reservation or not reserved_here or reserved_here.pk != reservation.pk
        ):
            return Response({"detail": "Table is reserved for another booking."}, status=409)
        guests_count = serializer.validated_data["guests_count"]
        if reservation:
            if reservation.status not in {
                Reservation.Status.AWAITING, Reservation.Status.CONFIRMED
            }:
                return Response(
                    {"detail": "Reservation cannot be checked in."}, status=409
                )
            guests_count = reservation.guests_count
            if guests_count > table.capacity:
                return Response(
                    {"detail": "Guest count exceeds table capacity."}, status=400
                )
            previous_table = reservation.table
            reservation.table = table
            reservation.status = Reservation.Status.CHECKED_IN
            reservation.save(update_fields=["table", "status", "updated_at"])
            record_reservation_event(
                reservation, request.user, "checked_in", {"table": table.number}
            )
            if (
                previous_table
                and previous_table.pk != table.pk
                and previous_table.status == DiningTable.Status.RESERVED
            ):
                previous_table.status = DiningTable.Status.FREE
                previous_table.save(update_fields=["status"])
        elif guests_count > table.capacity:
            return Response(
                {"detail": "Guest count exceeds table capacity."}, status=400
            )
        table.status = DiningTable.Status.OCCUPIED
        table.current_guests = guests_count
        table.assigned_waiter = request.user
        table.save(update_fields=["status", "current_guests", "assigned_waiter"])
        return Response(DiningTableSerializer(table).data)


@extend_schema(tags=["Tables"], responses=DiningTableSerializer)
class ReleaseTableView(GenericAPIView):
    permission_classes = [IsAdminOrWaiter]
    serializer_class = DiningTableSerializer

    @extend_schema(operation_id="tables_release")
    @transaction.atomic
    def post(self, request, pk):
        table = DiningTable.objects.select_for_update().filter(pk=pk).first()
        if not table:
            return Response({"detail": "Table not found."}, status=404)
        if table.orders.exclude(
            status__in=[Order.Status.COMPLETED, Order.Status.CANCELLED]
        ).exists():
            return Response(
                {"detail": "An active order must be paid or closed before releasing."},
                status=409,
            )
        table.status = DiningTable.Status.FREE
        table.current_guests = 0
        table.assigned_waiter = None
        table.save(update_fields=["status", "current_guests", "assigned_waiter"])
        return Response(DiningTableSerializer(table).data)


class OrderViewSet(viewsets.ViewSet):
    permission_classes = [IsAdminOrWaiter]

    @extend_schema(
        tags=["Orders"],
        operation_id="orders_list",
        responses=OrderListResponseSerializer,
    )
    def list(self, request):
        queryset = Order.objects.select_related("table", "waiter").prefetch_related(
            "items", "payments"
        )
        if not request.user.is_superuser and _profile(request.user).role == StaffProfile.Role.WAITER:
            queryset = queryset.filter(waiter=request.user)
        selected_status = request.query_params.get("status")
        order_type = request.query_params.get("order_type")
        search = request.query_params.get("search", "").strip()
        if order_type:
            queryset = queryset.filter(order_type=order_type)
        if search:
            queryset = queryset.filter(
                Q(number__icontains=search)
                | Q(guest_name__icontains=search)
                | Q(table__number__icontains=search)
            )
        count_queryset = queryset
        if selected_status:
            queryset = queryset.filter(status=selected_status)
        base = count_queryset
        counts = {
            "active": base.exclude(
                status__in=[Order.Status.COMPLETED, Order.Status.CANCELLED]
            ).count(),
            "new": base.filter(status=Order.Status.NEW).count(),
            "preparing": base.filter(status=Order.Status.PREPARING).count(),
            "ready": base.filter(status=Order.Status.READY).count(),
        }
        return Response({
            "summary": counts,
            "results": OrderSerializer(queryset, many=True).data,
        })

    @extend_schema(
        tags=["Orders"],
        operation_id="orders_create",
        request=OrderCreateSerializer,
        responses={201: OrderDetailSerializer},
    )
    def create(self, request):
        serializer = OrderCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        table = data.get("table")
        if table and table.status == DiningTable.Status.RESERVED:
            reservation = data.get("reservation")
            if not reservation or reservation.table_id != table.id:
                return Response({"table": "Table is reserved."}, status=409)
        with transaction.atomic():
            order = Order.objects.create(
                order_type=data["order_type"],
                table=table,
                reservation=data.get("reservation"),
                waiter=request.user,
                guest_name=data.get("guest_name", ""),
                guest_count=data["guest_count"],
                comment=data.get("comment", ""),
            )
            self._add_items(order, data["items"])
            order.recalculate_total()
            if table:
                table.status = DiningTable.Status.OCCUPIED
                table.current_guests = data["guest_count"]
                table.assigned_waiter = request.user
                table.save(update_fields=["status", "current_guests", "assigned_waiter"])
            if order.reservation_id:
                reservation = order.reservation
                reservation.status = Reservation.Status.CHECKED_IN
                reservation.save(update_fields=["status", "updated_at"])
                record_reservation_event(
                    reservation, request.user, "order_created", {"order": order.number}
                )
            record_order_event(order, request.user, "created", {"status": order.status})
        return Response(_order_data(order, detail=True), status=status.HTTP_201_CREATED)

    @staticmethod
    def _add_items(order, items):
        for item in items:
            dish = item["dish"]
            OrderItem.objects.create(
                order=order,
                dish=dish,
                title_snapshot=dish.title,
                unit_price=dish.price,
                quantity=item["quantity"],
                notes=item.get("notes", ""),
                station=dish.kitchen_station,
            )

    @extend_schema(
        tags=["Orders"],
        operation_id="orders_retrieve",
        responses=OrderDetailSerializer,
    )
    def retrieve(self, request, pk=None):
        order = self._get_order(pk)
        if not self._can_access_order(request.user, order):
            return Response({"detail": "Not found."}, status=404)
        return Response(_order_data(order, detail=True))

    @staticmethod
    def _can_access_order(user, order):
        profile = _profile(user)
        return (
            user.is_superuser
            or (profile and profile.role == StaffProfile.Role.ADMIN)
            or order.waiter_id == user.id
        )

    @staticmethod
    def _get_order(pk, lock=False):
        queryset = Order.objects.select_related("table", "waiter").prefetch_related(
            "items", "payments", "history"
        )
        if lock:
            queryset = queryset.select_for_update()
        order = queryset.filter(pk=pk).first()
        if not order:
            raise Http404("Order not found.")
        return order

    @extend_schema(
        tags=["Orders"],
        operation_id="orders_add_items",
        request=AddOrderItemsSerializer,
        responses=OrderDetailSerializer,
    )
    @transaction.atomic
    def add_items(self, request, pk=None):
        order = self._get_order(pk, lock=True)
        if not self._can_access_order(request.user, order):
            return Response({"detail": "Not found."}, status=404)
        if order.status in {Order.Status.COMPLETED, Order.Status.CANCELLED}:
            return Response({"detail": "Closed orders cannot be changed."}, status=409)
        serializer = AddOrderItemsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            self._add_items(order, serializer.validated_data["items"])
            order.recalculate_total()
            record_order_event(
                order, request.user, "items_added",
                {"items_added": len(serializer.validated_data["items"])},
            )
        return Response(_order_data(order, detail=True))

    @extend_schema(
        tags=["Orders"],
        operation_id="orders_pay",
        request=PayOrderSerializer,
        responses=OrderDetailSerializer,
    )
    def pay(self, request, pk=None):
        serializer = PayOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            order = self._get_order(pk, lock=True)
            if not self._can_access_order(request.user, order):
                return Response({"detail": "Not found."}, status=404)
            if order.status in {Order.Status.COMPLETED, Order.Status.CANCELLED}:
                return Response({"detail": "Order is already closed."}, status=409)
            balance = order.balance
            amount = serializer.validated_data.get("amount", balance)
            if balance <= 0 or amount > balance:
                return Response(
                    {"amount": "Payment cannot exceed the remaining balance."}, status=400
                )
            payment = Payment.objects.create(
                order=order,
                amount=amount,
                method=serializer.validated_data["method"],
                received_by=request.user,
            )
            order.paid_amount += amount
            fields = ["paid_amount", "updated_at"]
            if order.paid_amount >= order.total_amount:
                order.status = Order.Status.COMPLETED
                fields.append("status")
            order.save(update_fields=fields)
            record_order_event(
                order, request.user, "payment_received",
                {"payment_id": payment.id, "amount": str(payment.amount),
                 "method": payment.method},
            )
            if order.status == Order.Status.COMPLETED and order.table_id:
                release_table_if_clear(order.table)
        return Response(_order_data(order, detail=True))

    @extend_schema(
        tags=["Orders"],
        operation_id="orders_transfer_table",
        request=TransferTableSerializer,
        responses=OrderDetailSerializer,
    )
    @transaction.atomic
    def transfer_table(self, request, pk=None):
        order = self._get_order(pk, lock=True)
        if not self._can_access_order(request.user, order):
            return Response({"detail": "Not found."}, status=404)
        if order.status in {Order.Status.COMPLETED, Order.Status.CANCELLED}:
            return Response({"detail": "Closed orders cannot be transferred."}, status=409)
        target_id = request.data.get("table_id")
        if not target_id:
            return Response({"table_id": "This field is required."}, status=400)
        target = DiningTable.objects.select_for_update().filter(pk=target_id).first()
        if not target:
            return Response({"detail": "Table not found."}, status=404)
        if target.pk != order.table_id and target.status != DiningTable.Status.FREE:
            return Response({"detail": "Target table is not free."}, status=409)
        previous = order.table
        order.table = target
        order.order_type = Order.Type.DINE_IN
        order.save(update_fields=["table", "order_type", "updated_at"])
        target.status = DiningTable.Status.OCCUPIED
        target.current_guests = order.guest_count
        target.assigned_waiter = request.user
        target.save(update_fields=["status", "current_guests", "assigned_waiter"])
        record_order_event(
            order, request.user, "table_transferred",
            {"from": previous.number if previous else None, "to": target.number},
        )
        if previous and previous.pk != target.pk:
            release_table_if_clear(previous)
        return Response(_order_data(order, detail=True))

    @extend_schema(
        tags=["Orders"],
        operation_id="orders_comment",
        request=CommentSerializer,
        responses=OrderDetailSerializer,
    )
    @transaction.atomic
    def comment(self, request, pk=None):
        order = self._get_order(pk, lock=True)
        if not self._can_access_order(request.user, order):
            return Response({"detail": "Not found."}, status=404)
        comment = str(request.data.get("comment", "")).strip()
        if not comment:
            return Response({"comment": "This field is required."}, status=400)
        order.comment = comment
        order.save(update_fields=["comment", "updated_at"])
        record_order_event(order, request.user, "comment_added", {"comment": comment})
        return Response(_order_data(order, detail=True))


@extend_schema(tags=["Waiter"])
class MyTablesView(APIView):
    permission_classes = [IsAdminOrWaiter]

    @extend_schema(tags=["Waiter"], responses=WaiterTablesResponseSerializer)
    def get(self, request):
        tables = DiningTable.objects.filter(
            assigned_waiter=request.user,
            status__in=[DiningTable.Status.OCCUPIED, DiningTable.Status.RESERVED],
        ).select_related("assigned_waiter").prefetch_related("orders__items")
        result = []
        ready_count = 0
        active_orders = 0
        for table in tables:
            orders = list(
                table.orders.exclude(
                    status__in=[Order.Status.COMPLETED, Order.Status.CANCELLED]
                ).prefetch_related("items").order_by("-created_at")
            )
            ready_items = [
                {"id": item.id, "dish": item.title_snapshot, "order": item.order.number}
                for order in orders for item in order.items.filter(status=OrderItem.Status.READY)
            ]
            ready_count += len(ready_items)
            active_orders += len(orders)
            result.append({
                **DiningTableSerializer(table).data,
                "active_orders": OrderSerializer(orders, many=True).data,
                "ready_items": ready_items,
            })
        return Response({
            "summary": {
                "tables": len(result),
                "active_orders": active_orders,
                "ready_items": ready_count,
            },
            "results": result,
        })


@extend_schema(tags=["Waiter"], responses=OrderDetailSerializer)
class MarkServedView(GenericAPIView):
    permission_classes = [IsAdminOrWaiter]
    serializer_class = OrderDetailSerializer

    @extend_schema(tags=["Waiter"])
    @transaction.atomic
    def post(self, request, pk):
        order = Order.objects.select_for_update().filter(pk=pk).first()
        if not order:
            return Response({"detail": "Order not found."}, status=404)
        if (
            not request.user.is_superuser
            and _profile(request.user).role == StaffProfile.Role.WAITER
            and order.waiter_id != request.user.id
        ):
            return Response({"detail": "Not found."}, status=404)
        ready_items = order.items.filter(status=OrderItem.Status.READY)
        if not ready_items.exists():
            return Response({"detail": "There are no ready items to serve."}, status=409)
        ready_items.update(status=OrderItem.Status.SERVED, updated_at=timezone.now())
        refresh_order_status(order)
        record_order_event(order, request.user, "items_served", {})
        return Response(_order_data(order, detail=True))


@extend_schema(
    tags=["Kitchen"],
    parameters=[OpenApiParameter("station", str, required=False, enum=["all", "hot", "cold"])],
)
class KitchenQueueView(APIView):
    permission_classes = [IsAdminOrKitchen]

    @extend_schema(responses=KitchenQueueResponseSerializer)
    def get(self, request):
        station = request.query_params.get("station", "all")
        if station not in {"all", "hot", "cold"}:
            return Response({"station": "Choose all, hot or cold."}, status=400)
        queryset = OrderItem.objects.filter(
            status__in=[OrderItem.Status.NEW, OrderItem.Status.PREPARING,
                        OrderItem.Status.READY]
        ).select_related("order", "order__table", "dish")
        if station != "all":
            queryset = queryset.filter(station=station)
        now = timezone.now()
        groups = {"new": [], "preparing": [], "ready": []}
        for item in queryset.order_by("created_at"):
            groups[item.status].append({
                "id": item.id,
                "order_id": item.order_id,
                "order_number": item.order.number,
                "table": item.order.table.number if item.order.table else None,
                "dish": item.title_snapshot,
                "quantity": item.quantity,
                "station": item.station,
                "notes": item.notes,
                "status": item.status,
                "elapsed_minutes": max(
                    0, int((now - item.created_at).total_seconds() // 60)
                ),
                "created_at": item.created_at,
            })
        return Response({"station": station, **groups})


class KitchenOrderActionView(GenericAPIView):
    permission_classes = [IsAdminOrKitchen]
    serializer_class = OrderDetailSerializer
    target_status = None
    allowed_status = None
    event_name = ""

    @extend_schema(responses=OrderDetailSerializer)
    @transaction.atomic
    def post(self, request, pk):
        order = Order.objects.select_for_update().filter(pk=pk).first()
        if not order:
            return Response({"detail": "Order not found."}, status=404)
        items = order.items.select_for_update().filter(status=self.allowed_status)
        if not items.exists():
            return Response(
                {"detail": f"Order has no {self.allowed_status} items."}, status=409
            )
        items.update(status=self.target_status, updated_at=timezone.now())
        refresh_order_status(order)
        record_order_event(order, request.user, self.event_name, {})
        return Response(_order_data(order, detail=True))


@extend_schema(tags=["Kitchen"], responses=OrderDetailSerializer)
class StartKitchenOrderView(KitchenOrderActionView):
    target_status = OrderItem.Status.PREPARING
    allowed_status = OrderItem.Status.NEW
    event_name = "preparation_started"


@extend_schema(tags=["Kitchen"], responses=OrderDetailSerializer)
class ReadyKitchenOrderView(KitchenOrderActionView):
    target_status = OrderItem.Status.READY
    allowed_status = OrderItem.Status.PREPARING
    event_name = "marked_ready"


def _period_dates(params):
    today = timezone.localdate()
    period = params.get("period", "today")
    if period == "today":
        return today, today
    if period == "7d":
        return today - timedelta(days=6), today
    if period == "month":
        return today.replace(day=1), today
    if period == "custom":
        try:
            start = date.fromisoformat(params.get("start_date", ""))
            end = date.fromisoformat(params.get("end_date", ""))
        except ValueError:
            raise DRFValidationError(
                {"start_date": "For custom periods provide YYYY-MM-DD start_date and end_date."}
            )
        if end < start:
            raise DRFValidationError({"end_date": "Must be on or after start_date."})
        if (end - start).days > 366:
            raise DRFValidationError({"end_date": "Custom range cannot exceed 367 days."})
        return start, end
    raise DRFValidationError({"period": "Choose today, 7d, month or custom."})


def _paid_orders(start, end):
    start_dt = timezone.make_aware(datetime.combine(start, time.min))
    end_dt = timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min))
    return Order.objects.filter(
        status=Order.Status.COMPLETED, created_at__gte=start_dt, created_at__lt=end_dt
    )


@extend_schema(tags=["Analytics"])
class ShiftOverviewView(APIView):
    permission_classes = [IsAdminOrWaiter]

    @extend_schema(responses=ShiftOverviewResponseSerializer)
    def get(self, request):
        today = timezone.localdate()
        active_shift = Shift.objects.filter(is_active=True).order_by("-starts_at").first()
        shift_orders = Order.objects.filter(created_at__date=today).exclude(
            status=Order.Status.CANCELLED
        )
        revenue = shift_orders.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")
        order_count = shift_orders.count()
        average = revenue / order_count if order_count else Decimal("0")
        reservations = Reservation.objects.filter(
            date=today,
            status__in=[Reservation.Status.AWAITING, Reservation.Status.CONFIRMED],
        )
        nearest = reservations.order_by("time").first()
        active_orders = Order.objects.exclude(
            status__in=[Order.Status.COMPLETED, Order.Status.CANCELLED]
        ).select_related("table").prefetch_related("items")[:20]
        table_counts = {
            "total": DiningTable.objects.count(),
            "occupied": DiningTable.objects.filter(status=DiningTable.Status.OCCUPIED).count(),
            "reserved": DiningTable.objects.filter(status=DiningTable.Status.RESERVED).count(),
            "free": DiningTable.objects.filter(status=DiningTable.Status.FREE).count(),
        }
        payload = {
            "shift": {
                "id": active_shift.id if active_shift else None,
                "name": active_shift.name if active_shift else "Текущая смена",
                "starts_at": active_shift.starts_at if active_shift else None,
                "ends_at": active_shift.ends_at if active_shift else None,
            },
            "kpis": {
                "revenue": revenue,
                "orders": order_count,
                "guests": shift_orders.aggregate(total=Sum("guest_count"))["total"] or 0,
                "reservations": Reservation.objects.filter(date=today).count(),
                "average_check": average.quantize(Decimal("0.01")),
                "tables_occupied": table_counts["occupied"],
                "tables_total": table_counts["total"],
            },
            "table_occupancy": table_counts,
            "upcoming_reservations": {
                "nearest_time": nearest.time if nearest else None,
                "awaiting_confirmation": reservations.filter(
                    status=Reservation.Status.AWAITING
                ).count(),
                "results": _reservation_data_list(reservations.order_by("time")[:10]),
            },
            "active_orders": OrderSerializer(active_orders, many=True).data,
            "quick_stats": {
                "new_orders": shift_orders.filter(status=Order.Status.NEW).count(),
                "preparing_orders": shift_orders.filter(status=Order.Status.PREPARING).count(),
                "ready_orders": shift_orders.filter(status=Order.Status.READY).count(),
            },
        }
        payload["kpis"]["revenue"] = format(revenue, ".2f")
        payload["kpis"]["average_check"] = format(average, ".2f")
        return Response(payload)


def _reservation_data_list(reservations):
    return ReservationSerializer(reservations, many=True).data


@extend_schema(
    tags=["Analytics"],
    parameters=[
        OpenApiParameter("period", str, required=False, enum=["today", "7d", "month", "custom"]),
        OpenApiParameter("start_date", str, required=False),
        OpenApiParameter("end_date", str, required=False),
    ],
)
class AnalyticsReportView(APIView):
    permission_classes = [IsAdmin]

    @extend_schema(responses=AnalyticsReportResponseSerializer)
    def get(self, request):
        start, end = _period_dates(request.query_params)
        orders = _paid_orders(start, end).prefetch_related("items", "items__dish")
        revenue = orders.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")
        channels = []
        for channel, label in Order.Type.choices:
            channel_orders = orders.filter(order_type=channel)
            channel_revenue = channel_orders.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")
            channels.append({
                "order_type": channel,
                "label": label,
                "orders": channel_orders.count(),
                "revenue": channel_revenue,
                "share_percent": (
                    (channel_revenue * 100 / revenue).quantize(Decimal("0.01"))
                    if revenue else Decimal("0.00")
                ),
            })
        by_day = {}
        popular = {}
        for order in orders:
            day = timezone.localtime(order.created_at).date().isoformat()
            by_day[day] = by_day.get(day, Decimal("0")) + order.total_amount
            for item in order.items.all():
                entry = popular.setdefault(
                    item.dish_id,
                    {"dish_id": item.dish_id, "title": item.title_snapshot,
                     "quantity": 0, "revenue": Decimal("0")},
                )
                entry["quantity"] += item.quantity
                entry["revenue"] += item.line_total
        days = (end - start).days + 1
        previous_end = start - timedelta(days=1)
        previous_start = previous_end - timedelta(days=days - 1)
        previous_revenue = _paid_orders(previous_start, previous_end).aggregate(
            total=Sum("total_amount")
        )["total"] or Decimal("0")
        revenue_change = (
            ((revenue - previous_revenue) * 100 / previous_revenue).quantize(Decimal("0.01"))
            if previous_revenue else None
        )
        payload = {
            "period": {"start_date": start, "end_date": end},
            "revenue": revenue,
            "time_series": [
                {
                    "date": (start + timedelta(days=offset)).isoformat(),
                    "revenue": by_day.get(
                        (start + timedelta(days=offset)).isoformat(), Decimal("0")
                    ),
                }
                for offset in range(days)
            ],
            "channels": channels,
            "popular_dishes": sorted(
                popular.values(),
                key=lambda item: (-item["quantity"], item["title"]),
            )[:10],
            "comparison": {
                "previous_start_date": previous_start,
                "previous_end_date": previous_end,
                "previous_revenue": previous_revenue,
                "revenue_change_percent": revenue_change,
            },
        }
        payload["revenue"] = format(revenue, ".2f")
        for item in payload["time_series"]:
            item["revenue"] = format(item["revenue"], ".2f")
        for channel in payload["channels"]:
            channel["revenue"] = format(channel["revenue"], ".2f")
            channel["share_percent"] = format(channel["share_percent"], ".2f")
        for dish in payload["popular_dishes"]:
            dish["revenue"] = format(dish["revenue"], ".2f")
        payload["comparison"]["previous_revenue"] = format(previous_revenue, ".2f")
        payload["comparison"]["revenue_change_percent"] = (
            format(revenue_change, ".2f") if revenue_change is not None else None
        )
        return Response(payload)

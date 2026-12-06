from rest_framework.permissions import BasePermission

from .models import StaffProfile


class HasRestaurantRole(BasePermission):
    allowed_roles: tuple[str, ...] = ()

    def has_permission(self, request, view) -> bool:
        user = request.user
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        try:
            return user.staff_profile.role in self.allowed_roles
        except StaffProfile.DoesNotExist:
            return False


class IsAdmin(HasRestaurantRole):
    allowed_roles = (StaffProfile.Role.ADMIN,)


class IsAdminOrWaiter(HasRestaurantRole):
    allowed_roles = (StaffProfile.Role.ADMIN, StaffProfile.Role.WAITER)


class IsAdminOrKitchen(HasRestaurantRole):
    allowed_roles = (StaffProfile.Role.ADMIN, StaffProfile.Role.KITCHEN)

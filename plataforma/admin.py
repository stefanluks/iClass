from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

from .models import (
    Activity,
    CardDefinition,
    CardGift,
    CardInstance,
    CardPack,
    Classroom,
    Enrollment,
    Profile,
    ShopItem,
    ShopItemPurchase,
    Spin,
    StudentSubmission,
    TradingOffer,
    SpecialEvent,
    SpecialEventSubmission
)

User = get_user_model()


class ProfileInline(admin.StackedInline):
    model = Profile
    can_delete = False
    extra = 0
    readonly_fields = ("points", "coins", "total_points")


admin.site.unregister(User)
admin.site.register(SpecialEvent)
admin.site.register(Profile)

@admin.register(User)
class PlatformUserAdmin(UserAdmin):
    inlines = (ProfileInline,)


@admin.register(Classroom)
class ClassroomAdmin(admin.ModelAdmin):
    list_display = ("name", "teacher", "join_code", "is_active", "created_at")
    search_fields = ("name", "teacher__username", "join_code")
    list_filter = ("is_active",)


@admin.register(Activity)
class ActivityAdmin(admin.ModelAdmin):
    list_display = ("title", "classroom", "max_points", "is_open", "created_at")
    list_filter = ("is_open",)
    search_fields = ("title", "classroom__name")


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ("student", "classroom", "joined_at")
    search_fields = ("student__username", "classroom__name")


@admin.register(StudentSubmission)
class StudentSubmissionAdmin(admin.ModelAdmin):
    list_display = ("student", "activity", "status", "points_awarded", "submitted_at")
    list_filter = ("status",)
    readonly_fields = ("student", "activity", "answer", "submitted_at", "reviewed_at")


@admin.register(CardDefinition)
class CardDefinitionAdmin(admin.ModelAdmin):
    list_display = ("name", "pack", "rarity", "uploaded_image", "created_by", "created_at")
    list_filter = ("pack", "rarity")
    search_fields = ("name", "description")


@admin.register(CardPack)
class CardPackAdmin(admin.ModelAdmin):
    list_display = ("name", "created_by", "created_at")
    search_fields = ("name",)


@admin.register(CardInstance)
class CardInstanceAdmin(admin.ModelAdmin):
    list_display = ("definition", "owner", "color", "acquired_at")
    search_fields = ("definition__name", "owner__username")

    def has_change_permission(self, request, obj=None):
        if obj and obj.battle_royale_reservation_id:
            return False
        return super().has_change_permission(request, obj)



@admin.register(CardGift)
class CardGiftAdmin(admin.ModelAdmin):
    list_display = ("card", "sender", "recipient", "created_at")
    search_fields = ("card__definition__name", "sender__username", "recipient__username")
    readonly_fields = ("card", "sender", "recipient", "created_at")


@admin.register(ShopItem)
class ShopItemAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "stock", "is_active", "created_by", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "description", "created_by__username")


@admin.register(ShopItemPurchase)
class ShopItemPurchaseAdmin(admin.ModelAdmin):
    list_display = ("item", "student", "coins_spent", "created_at")
    search_fields = ("item__name", "student__username")
    readonly_fields = ("item", "student", "coins_spent", "created_at")


@admin.register(Spin)
class SpinAdmin(admin.ModelAdmin):
    list_display = ("student", "release", "card", "status", "created_at")
    readonly_fields = ("student", "release", "card", "status", "created_at")


@admin.register(TradingOffer)
class TradingOfferAdmin(admin.ModelAdmin):
    list_display = ("sender", "recipient", "offered_card", "requested_card", "status", "created_at")
    list_filter = ("status",)
    readonly_fields = (
        "sender",
        "recipient",
        "offered_card",
        "requested_card",
        "created_at",
        "updated_at",
    )


@admin.register(SpecialEventSubmission)
class SpecialEventSubmissionAdmin(admin.ModelAdmin):
    list_display = ("event", "submitted_by", "status", "submitted_at")
    list_filter = ("status",)
    search_fields = ("event__title", "submitted_by__username")
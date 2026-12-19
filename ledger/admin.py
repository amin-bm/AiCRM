# -*- coding: utf-8 -*-
"""Admin برای اپ ledger — فقط مشاهده/پشتیبانی؛ منطق مالی در Serviceهاست.

اسناد FINAL و تاریخچهٔ عملیات در این admin هم قابل ویرایش/حذف نیستند.
"""
from django.contrib import admin

from .models import (
    Account,
    AccountRole,
    AuditLog,
    Cheque,
    CostCenter,
    FiscalYear,
    LedgerSetting,
    MemberAccess,
    Party,
    PartyRole,
    Payment,
    Voucher,
    VoucherLine,
)


class VoucherLineInline(admin.TabularInline):
    model = VoucherLine
    extra = 0
    readonly_fields = ('account', 'debit', 'credit')

    def has_add_permission(self, request, obj=None):
        return bool(obj and obj.status == Voucher.Status.DRAFT)

    def has_change_permission(self, request, obj=None):
        return bool(obj and obj.status == Voucher.Status.DRAFT)

    def has_delete_permission(self, request, obj=None):
        return bool(obj and obj.status == Voucher.Status.DRAFT)


@admin.register(Voucher)
class VoucherAdmin(admin.ModelAdmin):
    list_display = ('number', 'date', 'voucher_type', 'status', 'company',
                    'fiscal_year', 'total_debit', 'total_credit', 'finalized_at')
    list_filter = ('status', 'voucher_type', 'company', 'fiscal_year')
    search_fields = ('number', 'description')
    date_hierarchy = 'date'
    inlines = [VoucherLineInline]
    readonly_fields = ('created_by', 'finalized_by', 'finalized_at',
                       'total_debit', 'total_credit', 'reverses',
                       'source_type', 'source_id')

    def has_add_permission(self, request):
        return False  # اسناد فقط از طریق Serviceها ساخته می‌شوند

    def has_change_permission(self, request, obj=None):
        return bool(obj is None or obj.status == Voucher.Status.DRAFT)

    def has_delete_permission(self, request, obj=None):
        return bool(obj is None or obj.status == Voucher.Status.DRAFT)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ('code', 'name', 'type', 'nature', 'level', 'parent',
                    'is_postable', 'party_linkable', 'is_active', 'company')
    list_filter = ('type', 'nature', 'is_active', 'company')
    search_fields = ('code', 'name')
    ordering = ('company', 'code')


@admin.register(Party)
class PartyAdmin(admin.ModelAdmin):
    list_display = ('name', 'roles_display', 'company', 'default_account', 'is_active')
    list_filter = ('is_active', 'company')
    search_fields = ('name',)

    @admin.display(description='نقش‌ها')
    def roles_display(self, obj):
        return '، '.join(obj.roles.values_list('name', flat=True))


@admin.register(FiscalYear)
class FiscalYearAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'start_date', 'end_date',
                    'is_active', 'is_closed', 'closed_at')
    list_filter = ('is_active', 'is_closed', 'company')


@admin.register(AccountRole)
class AccountRoleAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'is_system')
    list_filter = ('is_system', 'company')
    search_fields = ('name',)


@admin.register(MemberAccess)
class MemberAccessAdmin(admin.ModelAdmin):
    list_display = ('member', 'role')
    search_fields = ('member__user__username', 'member__company__name')


@admin.register(LedgerSetting)
class LedgerSettingAdmin(admin.ModelAdmin):
    list_display = ('company', 'currency_unit', 'ar_account', 'ap_account',
                    'sales_account', 'purchase_account', 'cogs_account',
                    'inventory_account', 'vat_output_account',
                    'vat_input_account', 'closing_account')


@admin.register(CostCenter)
class CostCenterAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'company', 'parent', 'is_active')
    list_filter = ('is_active', 'company')


@admin.register(PartyRole)
class PartyRoleAdmin(admin.ModelAdmin):
    list_display = ('name', 'code')


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'company', 'user', 'action',
                    'model_name', 'object_id', 'ip')
    list_filter = ('action', 'company')
    search_fields = ('user__username', 'action')
    date_hierarchy = 'created_at'
    readonly_fields = tuple(f.name for f in AuditLog._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class _TreasuryChequeAdminMixin:
    """فقط مشاهده — صدور/تسویه/ابطال اسناد از سرویس انجام می‌شود."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Payment)
class PaymentAdmin(_TreasuryChequeAdminMixin, admin.ModelAdmin):
    list_display = ('number', 'direction', 'date', 'party', 'cash_account',
                    'amount', 'method', 'status', 'company')
    list_filter = ('direction', 'status', 'company')
    search_fields = ('number', 'description')
    date_hierarchy = 'date'


@admin.register(Cheque)
class ChequeAdmin(_TreasuryChequeAdminMixin, admin.ModelAdmin):
    list_display = ('number', 'direction', 'cheque_no', 'party', 'amount',
                    'issue_date', 'due_date', 'status', 'company')
    list_filter = ('direction', 'status', 'company')
    search_fields = ('cheque_no', 'bank_name', 'party__name')
    date_hierarchy = 'issue_date'

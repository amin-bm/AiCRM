# -*- coding: utf-8 -*-
"""Admin برای اپ ledger — فقط مشاهده/پشتیبانی؛ منطق مالی در Serviceهاست.

اسناد FINAL و تاریخچهٔ عملیات در این admin هم قابل ویرایش/حذف نیستند.

استثنای مهم: **دو مدلِ مجوز** (``AccountRole`` و ``MemberAccess``) از قاعدهٔ
«فقط مشاهده» بیرون‌اند، چون ادمینِ آن‌ها همان مسیری‌ست که دسترسی واقعی به آن
داده می‌شود. برای همین ذخیره/حذفشان از دروازهٔ ``services.access`` رد می‌شود
(``obj.save()`` خالی نه) و سطرِ ``permission_change`` می‌سازند — واگر ادمین از
مسیرِ تاریخچه بپرد، تاریخچه فقط نیمی از ماجرا را می‌بیند: چه‌کسی چه دسترسی‌ای
گرفت، ولی از کجا.
"""
from django.contrib import admin
from django.db import transaction
from django.db.models import Count

from accounts.models import CompanyMember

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
from .services import access
from .services.audit import client_ip, log_event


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


# تاریخچه هر نقش، نام همهٔ اعضا را در خودش نگه نمی‌دارد؛ این سقف برای همین است.
_AFFECTED_PREVIEW = 25


@admin.register(AccountRole)
class AccountRoleAdmin(admin.ModelAdmin):
    list_display = ('name', 'company', 'is_system', 'member_count')
    list_filter = ('is_system', 'company')
    search_fields = ('name',)
    readonly_fields = ('created_by',)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(_member_count=Count('members'))

    @admin.display(description='اعضای این نقش', ordering='_member_count')
    def member_count(self, obj):
        """«قبل از ویرایش، بدان چند نفر زیرِ این نقش‌اند.» دامنهٔ انفجار را نشان می‌دهد."""
        count = getattr(obj, '_member_count', None)
        return obj.members.count() if count is None else count

    def get_readonly_fields(self, request, obj=None):
        fields = list(self.readonly_fields)
        if obj is not None and obj.is_system:
            # پرچمِ «نقش سیستمی» یعنی «مجوزهایش قراردادِ *کد* است». اگر از ادمین
            # قابل خاموش‌شدن بود، هر نقشِ دلخواهی می‌توانست خودش را سیستمی/غیرسیستمی
            # جا بزند و معنایِ پرچم را از دست بدهد.
            fields.append('is_system')
        return fields

    def save_model(self, request, obj, form, change):
        """تغییرِ ``permissions`` یعنی دسترسیِ همهِ اعضا یک‌جا عوض شد ⇒ سطرِ تاریخچه.

        تا اینجا ادمین بی‌صدا مجوزها را جایگزین می‌کرد؛ یک نقش با ۲۰ عضو می‌توانست
        یک‌روز ارتقا یا سقوط کند و در تاریخچه هیچ اثری نماند.
        """
        old_permissions = None
        if change:
            old_permissions = AccountRole.objects.filter(pk=obj.pk).values_list(
                'permissions', flat=True).first()

        with transaction.atomic():
            super().save_model(request, obj, form, change)
            if (change and old_permissions is not None
                    and list(old_permissions or []) != list(obj.permissions or [])):
                self._log_permissions_change(request, obj, old_permissions or [])

    def _log_permissions_change(self, request, role, old_permissions):
        """یک سطر با «قبل/بعد» + دامنهٔ اثر: چند عضو و چه‌کسی.

        شکلِ ``old``/``new`` عمداً هم‌خانوادهٔ ``_payload`` سرویس است (نام نقش +
        خودِ فهرست مجوزها) تا کسی که تاریخچه را می‌خواند یک قالب ببیند، نه دو قالب.
        """
        # ``role.members`` خودش ``MemberAccess`` است (نه ``CompanyMember``)؛ نامِ
        # کاربر یک پله پایین‌تر است. traversalِ اشتباه اینجا ``AttributeError``
        # می‌داد — یعنی دقیقاً همان مسیری که باید سطر می‌نوشت با خطا می‌مرد و
        # تغییرِ مجوزها باز هم بی‌صدا می‌ماند.
        members = list(role.members.select_related('member__user').order_by('pk'))
        base = {
            'role': role.name,
            'role_id': role.pk,
            'via': 'admin:accountrole',
            'affected_count': len(members),
            'affected_users': [m.member.user.username for m in members[:_AFFECTED_PREVIEW]],
        }
        log_event(
            role.company, request.user, AuditLog.Action.PERMISSION_CHANGE,
            obj=role,
            old={**base, 'permissions': list(old_permissions)},
            new={**base, 'permissions': list(role.permissions or [])},
            obj_repr=f'{role.name} — {len(members)} عضو',
            ip=client_ip(request),
        )


@admin.register(MemberAccess)
class MemberAccessAdmin(admin.ModelAdmin):
    list_display = ('member', 'role', 'assigned_by', 'assigned_at')
    search_fields = ('member__user__username', 'member__company__name')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('member', 'member__user')

    def get_form(self, request, obj=None, **kwargs):
        """نقش‌های شرکتِ دیگر در فرم پیشنهاد نشوند.

        ``access.grant()`` هم همین را می‌پرسد و ``ValueError`` می‌دهد؛ ولی پیامِ
        «گزینهٔ معتبر نیست» روی خودِ فرم خیلی بهتر از ۵۰۰ است و پیش از ذخیره گرفتن
        می‌ایستد. نگهبانِ دوم (سرویس) برای مسیرهای برنامه‌ای باقی می‌ماند.
        """
        form_class = super().get_form(request, obj, **kwargs)
        company_id = self._member_company_id(request, obj)
        if company_id is not None and 'role' in form_class.base_fields:
            form_class.base_fields['role'].queryset = AccountRole.objects.filter(
                company_id=company_id)
        return form_class

    def _member_company_id(self, request, obj=None):
        """شرکتِ عضوِ در حالِ تخصیص — از سطرِ فعلی یا از فیلدِ ``member`` فرم."""
        if obj is not None:
            return obj.member.company_id
        member_id = request.POST.get('member') or request.GET.get('member')
        if not member_id:
            return None
        return CompanyMember.objects.filter(pk=member_id).values_list(
            'company_id', flat=True).first()

    def save_model(self, request, obj, form, change):
        """هر ذخیره از دروازهٔ ``access`` — نه ``obj.save()`` خام.

        فیلدِ ``assigned_by`` اگر ادمین پر کرده باشد محترم است (دادهٔ رکورد)، وگرنه
        خودِ کاربرِ جاری؛ ولی سطرِ تاریخچه *همیشه* کاربرِ جاری است — سطرِ
        تاریخچه سند است، نه فرمِ پرشده.
        """
        actor = request.user
        ip = client_ip(request)
        assigned_by = obj.assigned_by or actor

        if not change:
            self._save_new(obj, assigned_by, actor, ip)
            return

        previous = MemberAccess.objects.filter(pk=obj.pk).first()
        if previous is None:
            self._save_new(obj, assigned_by, actor, ip)   # سطر حینِ فرم حذف شده بود
        elif previous.member_id != obj.member_id:
            # «انتقالِ دسترسی» بین دو عضو: اول سلب از قبلی، بعد اعطا به جدید.
            access.revoke(previous.member, assigned_by=actor, ip=ip)
            self._save_new(obj, assigned_by, actor, ip)
        elif previous.role_id != obj.role_id:
            self._save_new(obj, assigned_by, actor, ip)
        else:
            obj.save()      # تغییرِ مؤثری نبود (مثلاً فقط assigned_by) ⇒ بی‌سطرِ تاریخچه

    def _save_new(self, obj, assigned_by, actor, ip):
        """ذخیره از مسیرِ سرویس؛ ``pk`` را برمی‌گردانیم تا ادمین سرجایش بماند."""
        row = access.grant(obj.member, obj.role, assigned_by=assigned_by, ip=ip)
        obj.pk = row.pk

    def delete_model(self, request, obj):
        """حذف از این ادمین = سلبِ دسترسی؛ همان ``revoke`` سرویس، با سطرِ تاریخچه."""
        access.revoke(obj.member, assigned_by=request.user, ip=client_ip(request))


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


class AuditActionFilter(admin.SimpleListFilter):
    """فیلترِ «نوع عملیات» — با اکشن‌های پویا هم سازگار است.

    ``list_filter=('action',)`` فقط بر پایهٔ ``choices`` فیلد کار می‌کرد؛
    یعنی اکشن‌هایی که در ``AuditLog.Action`` اعلام نشده‌اند (و ۳۰ خانواده از
    ۳۹ خانوادهٔ این پروژه تا دیروز همان‌ها بودند) *اصلاً* در سایدبار نبودند و
    تاریخچه از آن‌ها کور بود. این فیلتر همان فهرست را می‌دهد، به‌علاوهٔ
    واریانت‌های پویا؛ و ``label_for`` هم ستونِ فهرست را فارسی می‌کند.
    """

    title = 'نوع عملیات'
    parameter_name = 'action'

    def lookups(self, request, model_admin):
        return AuditLog.filter_choices()

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(action=self.value())
        return queryset


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'company', 'user', 'action_label',
                    'model_name', 'object_id', 'ip')
    list_filter = (AuditActionFilter, 'company')
    search_fields = ('user__username', 'action')
    date_hierarchy = 'created_at'
    readonly_fields = tuple(f.name for f in AuditLog._meta.fields)

    @admin.display(ordering='action')
    def action_label(self, obj):
        """«نوع عملیات» به فارسی — حتی برای اکشن‌های پویا.

        ``action`` خام برای حسابرس ``inventory.movement.purchase_in`` است؛
        او باید «تراکنش موجودی — ورود خرید» را ببیند. جستجو (``search_fields``)
        هنوز روی خودِ کد کار می‌کند.
        """
        return AuditLog.label_for(obj.action)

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

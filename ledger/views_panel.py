# -*- coding: utf-8 -*-
"""ویوهای «پنل مستقل حسابداری»: داشبورد، کدینگ، اشخاص و تاریخچه.

چرا این فایل جدا از ``views.py`` است
-----------------------------------
``views.py`` کارِ *حسابداری* را انجام می‌دهد: ثبت/ویرایش/نهایی‌کردن سند،
سال مالی، خزانه و چک. این فایل کارِ *پنل* را می‌کند: صفحه‌های خواندنی‌ای
که کاربر از ``/panel/accounting/`` می‌بیند. دو دلیل برای جدا بودن:

1. ``views.py`` بزرگ است و تست‌هایش به رفتارِ *نوشتن* چسبیده‌اند؛ قاطی
   کردن صفحه‌های نمایشی با آن هم خوانایی می‌برد هم ریسک رگرسیون دارد.
2. قاعدهٔ نگهبانیِ پنل باید یک‌جا دیده شود: ``_panel_company`` هم شرکت را
   حل می‌کند و هم ``has_accounting_access`` را می‌پرسد. سایدبارِ
   ``panel_sidebar.html`` فقط *آرایش* است؛ نگهبان واقعی همین‌جاست.

سه قاعدهٔ ثابت این فایل
-----------------------
1. **هیچ صفحه‌ای عمومی نیست.** هر ویو ``login_required`` است و از
   ``_panel_company`` رد می‌شود.
2. **همهٔ پرس‌وجوها ``company``-قفل‌اند.** دادهٔ شرکت دیگر برنمی‌گردد.
3. **فقط خواندن.** نوشتن‌ها همان مسیرهای قدیمی ``views.py`` می‌مانند تا
   اعتبارسنجی/قفل/تاریخچه دو بار نوشته نشود (و دو رفتار نشود).
"""
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db.models import Count, Q, Sum
from django.shortcuts import render
from django.views.decorators.http import require_GET

# تعریفِ «چه حسابی نقد است» را از خودِ ماژول گزارش وام می‌گیریم تا داشبورد
# و گردش نقد یک قاعده داشته باشند (دو تعریف = دو عدد مختلف در یک صفحه).
from finreports.services.cashbank import cash_accounts

from .models import (Account, AuditLog, Cheque, FiscalYear, Party, Voucher,
                     VoucherLine)
from .permissions import has_accounting_access

# انتخاب شرکت عمداً از همان ``views.py`` قرض گرفته می‌شود: «شرکت فعالِ من»
# باید در همه‌جا یک رفتار داشته باشد، وگرنه پنل دادهٔ شرکتِ دیگری نشان می‌دهد.
from .views import _resolve_company

PAGE_SIZE = 40
RECENT_LIMIT = 8


def _panel_company(request, user):
    """شرکتِ فعالِ کاربر + نگهبانی. ``Company`` برمی‌گرداند یا ``PermissionDenied``.

    سایدبار فقط نشان می‌دهد «چه منوهایی هست»؛ این تابع تصمیم می‌گیرد که
    آیا کاربر *اصلاً* حق دیدن دادهٔ این شرکت را دارد یا نه.
    """
    company = _resolve_company(request, user)
    if company is None or not has_accounting_access(user, company):
        raise PermissionDenied('اجازهٔ دسترسی به حسابداری این شرکت را ندارید.')
    return company


def _page(request, queryset):
    """صفحه‌بندیِ یکدستِ فهرست‌های پنل.

    ``page`` خراب (حرف، صفر، یا شمارهٔ بیرون از فهرست) خطا نمی‌دهد: به
    صفحهٔ اول/آخر برمی‌گردد، چون هدفِ این صفحه‌ها فقط *دیدن* است.
    """
    paginator = Paginator(queryset, PAGE_SIZE)
    try:
        return paginator.page(request.GET.get('page') or 1)
    except PageNotAnInteger:
        return paginator.page(1)
    except EmptyPage:
        return paginator.page(paginator.num_pages)


def _text(value, limit=80):
    """رشتهٔ جستجو را امن و کوتاه می‌کند (بدون آن یک ``?q=`` طولانی، کوئری می‌کُشد)."""
    return (value or '').strip()[:limit]


def _cash_balance(company):
    """ماندهٔ نقد (صندوق + بانک) از کلِ اسناد *نهایی*.

    ``None`` یعنی شرکت حسابِ نقدِ قابل‌ثبتی ندارد (نه صفر!) — داشبورد باید
    بگوید «ندارد» نه اینکه عددِ صفرِ گمراه‌کننده نشان دهد.

    چرا *همهٔ* اسناد و نه فقط سال مالی جاری: صندوق/بانک حسابِ «مانده‌ای» است؛
    اگر فقط سال جاری جمع بشود، سر هر سال نو مانده بی‌دلیل صفر می‌شود.
    """
    accounts = cash_accounts(company)
    if not accounts.exists():
        return None
    agg = (VoucherLine.objects
           .filter(company=company,
                   voucher__status=Voucher.Status.FINAL,
                   account__in=accounts)
           .aggregate(debit=Sum('debit'), credit=Sum('credit')))
    debit = agg.get('debit') or Decimal('0.00')
    credit = agg.get('credit') or Decimal('0.00')
    return debit - credit


@login_required
@require_GET
def panel_dashboard(request):
    """داشبورد حسابداری: وضعیتِ امروزِ دفاتر + دسترسی سریع.

    اعداد عمداً کم‌هزینه‌اند (چند ``count``/``aggregate``) تا صفحه با یک
    نگاه بالا بیاید؛ جزئیاتِ تحلیلی جای خودش در ``finreports`` است.
    """
    user = request.user
    company = _panel_company(request, user)
    today = request.GET.get('today')  # فقط برای تست (تاریخ سررسید)

    fiscal_year = FiscalYear.objects.filter(company=company, is_active=True).first()

    vouchers = Voucher.objects.filter(company=company)
    draft_count = vouchers.filter(status=Voucher.Status.DRAFT).count()
    final_count = vouchers.filter(status=Voucher.Status.FINAL).count()

    parties_active = Party.objects.filter(company=company, is_active=True).count()
    accounts_count = (Account.objects.filter(company=company, is_active=True,
                                             is_postable=True).count())

    pending = Cheque.objects.filter(company=company, status=Cheque.Status.PENDING)
    cheques = {
        row['direction']: row
        for row in pending.values('direction').annotate(
            n=Count('id'), total=Sum('amount'))
    }
    overdue = pending.filter(due_date__lt=_today_or(today)).count()

    cash_balance = _cash_balance(company)

    ctx = {
        'panel': 'accounting',
        'active_page': 'dashboard',
        'company': company,
        'fiscal_year': fiscal_year,
        'stat_final_vouchers': final_count,
        'stat_draft_vouchers': draft_count,
        'stat_parties': parties_active,
        'stat_accounts': accounts_count,
        # ``cash_balance=None`` یعنی شرکت حسابِ نقدِ قابل‌ثبتی *ندارد*؛ ``has_cash``
        # به قالب اجازه می‌دهد صفر را از «ندارد» تشخیص دهد (نه خالی، نه خط‌تیره).
        'cash_balance': cash_balance,
        'has_cash': cash_balance is not None,
        # جهت بدون چکِ جاری = ``None`` (نه dict صفر؛ تست‌ها همین را پین کرده‌اند).
        # قالب ``None`` را «—» و «چکی در جریان نیست» نشان می‌دهد، پس خالی رندر نمی‌شود.
        'cheques_receive': cheques.get(Cheque.Direction.RECEIVE),
        'cheques_pay': cheques.get(Cheque.Direction.PAY),
        'overdue_cheques': overdue,
        'recent_vouchers': (vouchers.select_related('fiscal_year')
                            .order_by('-date', '-id')[:RECENT_LIMIT]),
        'upcoming_cheques': (pending.select_related('party')
                             .order_by('due_date', 'id')[:RECENT_LIMIT]),
        'can_vouchers': _can(user, company, 'voucher.view'),
        'can_fiscal': _can(user, company, 'fiscal.view'),
        'can_report': _can(user, company, 'report.view'),
        'can_treasury': _can(user, company, 'treasury.view'),
        'can_cheques': _can(user, company, 'cheque.view'),
        # «امروز» برای پرچمِ سررسید عبورکرده در جدول داشبورد (مقایسه با due_date)
        'today': _today_or(None),
    }
    return render(request, 'ledger/dashboard.html', ctx)


def _today_or(raw):
    """تاریخِ امروز برای مقایسهٔ سررسید؛ ``?today=`` فقط برای تست است.

    چرا تست‌ها می‌توانند تاریخ بدهند: «چکِ سررسید گذشته» باید *قابل تست*
    باشد؛ بدون این، تست باید دستش می‌لغید و منتظر می‌ماند تا به واقعیتِ
    تقویم برسد. مقدار خراب = تاریخ امروز (نه خطا).
    """
    from datetime import date, datetime
    if raw:
        try:
            return datetime.strptime(str(raw), '%Y-%m-%d').date()
        except ValueError:
            pass
    return date.today()


def _can(user, company, permission):
    """مجوز را *بی‌خطر* می‌پرسد: خطا یعنی «ندارد»، نه سقوطِ صفحه.

    صفحهٔ داشبورد نباید به‌خاطر یک مجوزِ ناشناس بایستد؛ ولی همان‌جا هم
    لینکی نشان داده نمی‌شود که کاربر نتواند باز کند.
    """
    from .services.access import user_can
    try:
        return bool(user_can(user, company, permission))
    except Exception:
        return False


@login_required
@require_GET
def panel_accounts(request):
    """کدینگ حساب‌ها: فهرست + جستجو + فیلترِ نوع/وضعیت.

    اینجا فقط *دیدن* است؛ افزودن/ویرایش حساب از مسیرهای دیگر (بوت‌استرپ
    چارت یا ادمین) انجام می‌شود تا اعتبارسنجیِ کدینگ یک‌جا بماند.
    """
    company = _panel_company(request, request.user)

    qs = (Account.objects.filter(company=company)
          .select_related('parent')
          .annotate(lines=Count('voucher_lines')))

    q = _text(request.GET.get('q'))
    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(name__icontains=q))

    # شمارشِ چیپ‌ها روی همان مجموعه‌ای است که *فیلتر نوع* روی آن اعمال نشده،
    # وگرنه بعد از انتخاب یک نوع، همهٔ چیپ‌ها صفر/تک‌تایی می‌شوند.
    summary = ([{'type': value, 'label': label,
                 'n': qs.filter(type=value).count()}
                for value, label in Account.Type.choices]
               if qs.exists() else [])
    total = qs.count()

    # مقدارِ ناشناخته «پاک» می‌شود، نه فقط نادیده: فیلترِ بی‌اثر نباید در
    # Context هم بماند، وگرنه صفحه می‌گوید «نوع: X» در حالی که داده‌ها
    # بی‌فیلترند و کاربر فکر می‌کند چیزی هست که نیست.
    atype = request.GET.get('type') or ''
    if atype in dict(Account.Type.choices):
        qs = qs.filter(type=atype)
    else:
        atype = ''

    state = request.GET.get('state') or ''
    if state == 'active':
        qs = qs.filter(is_active=True)
    elif state == 'inactive':
        qs = qs.filter(is_active=False)
    else:
        state = ''

    if request.GET.get('postable') == '1':
        qs = qs.filter(is_postable=True)

    return render(request, 'ledger/account_list.html', {
        'panel': 'accounting',
        'active_page': 'accounts',
        'company': company,
        'page_obj': _page(request, qs.order_by('code')),
        'q': q,
        'type': atype,
        'state': state,
        'postable': request.GET.get('postable') == '1',
        'type_choices': Account.Type.choices,
        'type_labels': dict(Account.Type.choices),
        'summary': summary,
        'total': total,
    })


@login_required
@require_GET
def panel_parties(request):
    """اشخاص ( طرف‌حساب‌ها): فهرست + جستجو + فیلتر نقش/فعالیت."""
    company = _panel_company(request, request.user)

    qs = (Party.objects.filter(company=company)
          .select_related('default_account')
          .prefetch_related('roles')
          .annotate(lines=Count('voucher_lines')))

    q = _text(request.GET.get('q'))
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(phone__icontains=q)
                       | Q(national_id__icontains=q))

    role = request.GET.get('role') or ''
    if role.isdigit():
        qs = qs.filter(roles__id=int(role)).distinct()
    else:
        role = ''  # مثل ``type``: مقدار خراب هم در Context نمی‌ماند.

    state = request.GET.get('state') or ''
    if state == 'active':
        qs = qs.filter(is_active=True)
    elif state == 'inactive':
        qs = qs.filter(is_active=False)
    else:
        state = ''

    # ``PartyRole`` سراسری است (``company`` ندارد)؛ فقط نقش‌هایی را نشان می‌دهیم
    # که شخص‌های *همین شرکت* واقعاً استفاده می‌کنند تا فیلتر پر از گزینهٔ خالی نباشد.
    from .models import PartyRole
    roles = (PartyRole.objects
             .filter(parties__company=company)
             .distinct()
             .order_by('name'))
    return render(request, 'ledger/party_list.html', {
        'panel': 'accounting',
        'active_page': 'parties',
        'company': company,
        'page_obj': _page(request, qs.order_by('name')),
        'q': q,
        'role': role,
        'state': state,
        'roles': roles,
    })


@login_required
@require_GET
def panel_audit(request):
    """تاریخچهٔ عملیاتِ همین شرکت: جدیدترین اول، با فیلترِ رویداد و تاریخ.

    رویدادهای *سراسری* (مثل ورود/خروج که ``company=None`` دارند) عمداً
    نشان داده نمی‌شوند: این صفحه «تاریخچهٔ این شرکت» است و قاطی‌کردنش با
    رویدادهای کلِ سامانه، هم شلوغ می‌شود هم نشتیِ اطلاعاتی می‌سازد.
    """
    company = _panel_company(request, request.user)

    qs = (AuditLog.objects.filter(company=company)
          .select_related('user')
          .order_by('-created_at', '-id'))

    q = _text(request.GET.get('q'))
    if q:
        qs = qs.filter(Q(object_repr__icontains=q) | Q(model_name__icontains=q)
                       | Q(user__username__icontains=q))

    # فهرستِ گزینه‌ها ``filter_choices()`` است (ایستاها + واریانت‌های پویا مثل
    # ``inventory.doc_create.receipt``). اگر اعتبارسنجی فقط ``Action.choices`` را
    # ببیند، انتخابِ یک خانوادهٔ *پویا* بی‌صدا نادیده گرفته می‌شود و کاربر
    # «همهٔ» ردیف‌ها را می‌بیند در حالی که فیلتر را انتخاب کرده است.
    action = request.GET.get('action') or ''
    if action in {code for code, _ in AuditLog.filter_choices()}:
        qs = qs.filter(action=action)
    else:
        action = ''

    date_from = _date(request.GET.get('from'))
    date_to = _date(request.GET.get('to'))
    if date_from:
        qs = qs.filter(created_at__date__gte=date_from)
    if date_to:
        qs = qs.filter(created_at__date__lte=date_to)

    return render(request, 'ledger/audit_list.html', {
        'panel': 'accounting',
        'active_page': 'audit',
        'company': company,
        'page_obj': _page(request, qs),
        'q': q,
        'action': action,
        # همان تاریخی که واقعاً فیلتر کرده برمی‌گردانیم، نه خامِ ورودی:
        # وگرنه در کادرِ تاریخ چیزی می‌ماند که هیچ اثری نداشته است.
        'action_from': date_from.isoformat() if date_from else '',
        'action_to': date_to.isoformat() if date_to else '',
        # ``filter_choices`` ایستاها + واریانت‌های پویا را می‌دهد؛ با ``Action.choices``
        # فیلتر، خانواده‌های واقعی (چک/انبار/خرید و فروش) قایم می‌ماندند.
        'action_choices': AuditLog.filter_choices(),
    })


def _date(raw):
    """تاریخ ``YYYY-MM-DD`` یا ``None`` (مقدار خراب = فیلترِ بی‌اثر)."""
    from datetime import datetime
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw), '%Y-%m-%d').date()
    except ValueError:
        return None

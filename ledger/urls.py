# -*- coding: utf-8 -*-
"""URLهای اسناد حسابداری — همه با گیت لاگین/مجوز در ویو."""
from django.urls import path

from . import views
from . import views_cheques
from . import views_panel
from . import views_settings
from . import views_treasury

app_name = 'ledger'

urlpatterns = [
    path('', views.voucher_list, name='voucher_list'),
    path('new/', views.voucher_create, name='voucher_create'),
    path('<int:pk>/', views.voucher_detail, name='voucher_detail'),
    path('<int:pk>/edit/', views.voucher_update, name='voucher_update'),
    path('<int:pk>/finalize/', views.voucher_finalize, name='voucher_finalize'),
    path('<int:pk>/reverse/', views.voucher_reverse, name='voucher_reverse'),
    path('<int:pk>/delete/', views.voucher_delete, name='voucher_delete'),

    # سال مالی / بستن و بازکردن دورهٔ مالی
    path('fiscal/', views.fiscal_year_list, name='fiscal_year_list'),
    path('fiscal/new/', views.fiscal_year_create, name='fiscal_year_create'),
    path('fiscal/carryforward/', views.fiscal_year_open_new, name='fiscal_year_open_new'),
    path('fiscal/<int:pk>/close/', views.fiscal_year_close, name='fiscal_year_close'),
    path('fiscal/<int:pk>/reopen/', views.fiscal_year_reopen, name='fiscal_year_reopen'),

    # خزانه: دریافت/پرداخت
    path('treasury/', views_treasury.treasury_list, name='treasury_list'),
    path('treasury/new/', views_treasury.treasury_create, name='treasury_create'),
    path('treasury/<int:pk>/', views_treasury.treasury_detail, name='treasury_detail'),
    path('treasury/<int:pk>/cancel/', views_treasury.treasury_cancel, name='treasury_cancel'),

    # چک (دریافتنی/پرداختنی): صدور، وصول/پاس، برگشت، ابطال + سررسید
    path('cheques/', views_cheques.cheque_list, name='cheque_list'),
    path('cheques/new/', views_cheques.cheque_create, name='cheque_create'),
    path('cheques/maturity/', views_cheques.cheque_maturity, name='cheque_maturity'),
    path('cheques/<int:pk>/', views_cheques.cheque_detail, name='cheque_detail'),
    path('cheques/<int:pk>/settle/', views_cheques.cheque_settle, name='cheque_settle'),
    path('cheques/<int:pk>/bounce/', views_cheques.cheque_bounce, name='cheque_bounce'),
    path('cheques/<int:pk>/cancel/', views_cheques.cheque_cancel, name='cheque_cancel'),

    # --- پنل مستقل حسابداری ---
    # این‌ها صفحه‌های «خواندنی» مستقل‌اند (از ``/panel/accounting/`` می‌آیند)
    # و عمداً با مسیرهای عملیاتیِ بالا قاطی نشده‌اند.
    path('panel/', views_panel.panel_dashboard, name='panel_dashboard'),
    path('panel/accounts/', views_panel.panel_accounts, name='panel_accounts'),
    path('panel/parties/', views_panel.panel_parties, name='panel_parties'),
    path('panel/audit/', views_panel.panel_audit, name='panel_audit'),

    # --- تنظیمات حسابداری شرکت (کدینگ پیش‌فرض + واحد پول)
    # گیت: setting.view برای دیدن / setting.edit برای ذخیره (داخل خود ویو)
    path('panel/settings/', views_settings.panel_settings, name='panel_settings'),
    path('panel/settings/save/', views_settings.panel_settings_save, name='panel_settings_save'),
]

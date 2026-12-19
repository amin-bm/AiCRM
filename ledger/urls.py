# -*- coding: utf-8 -*-
"""URLهای اسناد حسابداری — همه با گیت لاگین/مجوز در ویو."""
from django.urls import path

from . import views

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
]

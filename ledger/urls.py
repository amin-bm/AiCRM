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
]

# -*- coding: utf-8 -*-
"""URLهای خرید و فروش (زیرمسیر ``/trading/`` در core/urls.py)."""
from django.urls import path

from . import views

app_name = 'trading'

urlpatterns = [
    # خرید
    path('purchases/', views.purchase_list, name='purchase_list'),
    path('purchases/new/', views.purchase_create, name='purchase_create'),
    path('purchases/<int:pk>/', views.purchase_detail, name='purchase_detail'),
    path('purchases/<int:pk>/pay/', views.purchase_pay, name='purchase_pay'),
    path('purchases/<int:pk>/cancel/', views.purchase_cancel, name='purchase_cancel'),
    # فروش
    path('sales/', views.sales_list, name='sales_list'),
    path('sales/new/', views.sales_create, name='sales_create'),
    path('sales/<int:pk>/', views.sales_detail, name='sales_detail'),
    path('sales/<int:pk>/receive/', views.sales_receive, name='sales_receive'),
    path('sales/<int:pk>/cancel/', views.sales_cancel, name='sales_cancel'),
]

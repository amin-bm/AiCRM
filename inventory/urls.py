"""URLهای پنل انبارداری — جدا از پنل CRM و پنل حسابداری."""
from django.urls import path

from . import setup_views, views

app_name = 'inventory'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),

    # رسید و حواله انبار
    path('docs/', views.doc_list, name='doc-list'),
    path('docs/<slug:kind>/new/', views.doc_create, name='doc-create'),
    path('docs/<int:pk>/', views.doc_detail, name='doc-detail'),
    path('docs/<int:pk>/approve/', views.doc_approve, name='doc-approve'),
    path('docs/<int:pk>/cancel/', views.doc_cancel, name='doc-cancel'),

    # انتقال کالا
    path('transfer/', views.transfer_create, name='transfer'),

    # موجودی و گردش کالا
    path('stock/', views.stock_list, name='stock'),
    path('movements/', views.movement_list, name='movements'),

    # شمارش موجودی (انبارگردانی)
    path('counts/', views.count_list, name='count-list'),
    path('counts/new/', views.count_start, name='count-start'),
    path('counts/<int:pk>/', views.count_detail, name='count-detail'),
    path('counts/<int:pk>/lines/', views.count_add_line, name='count-add-line'),
    path('counts/lines/<int:pk>/record/', views.count_record, name='count-record'),
    path('counts/<int:pk>/apply/', views.count_apply, name='count-apply'),
    path('counts/<int:pk>/cancel/', views.count_cancel, name='count-cancel'),

    # گزارش انبار
    path('report/', views.report, name='report'),

    # تنظیمات: انبارها و دسترسی انبارداران
    path('setup/warehouses/', setup_views.warehouse_list, name='setup-warehouses'),
    path('setup/warehouses/<int:pk>/edit/', setup_views.warehouse_edit,
         name='warehouse-edit'),
    path('setup/staff/', setup_views.staff_list, name='setup-staff'),
    path('setup/staff/<int:pk>/edit/', setup_views.staff_edit, name='staff-edit'),
]

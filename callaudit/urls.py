# -*- coding: utf-8 -*-
from django.urls import path

from . import views

app_name = 'callaudit'

urlpatterns = [
    path('', views.panel_calls, name='list'),
    path('upload/', views.call_upload, name='upload'),
    path('import/', views.call_import, name='import'),
    path('worker/start/', views.call_worker_start, name='worker-start'),
    path('<int:pk>/', views.call_detail, name='detail'),
    path('<int:pk>/status/', views.call_status, name='status'),
    path('<int:pk>/requeue/', views.call_requeue, name='requeue'),
    path('<int:pk>/delete/', views.call_delete, name='delete'),
]

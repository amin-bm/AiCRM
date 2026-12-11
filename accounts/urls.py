from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

urlpatterns = [
    path('register/', views.register, name='register'),
    path('pending/', views.pending, name='pending'),
    path('create-company/', views.create_company, name='create_company'),
    path('switch-company/<int:company_id>/', views.switch_company, name='switch_company'),
    path('login/', views.RoleAwareLoginView.as_view(), name='login'),
    path('logout/', LogoutView.as_view(), name='logout'),
]

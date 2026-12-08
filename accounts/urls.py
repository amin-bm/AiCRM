from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

urlpatterns = [
    path('register/', views.register, name='register'),
    path('pending/', views.pending, name='pending'),
    path('login/', views.RoleAwareLoginView.as_view(), name='login'),
    path('logout/', LogoutView.as_view(), name='logout'),
]

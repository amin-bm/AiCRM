from django.urls import path

from . import views

app_name = 'deals'

urlpatterns = [
    path('', views.deal_board, name='board'),
    path('create/', views.deal_create, name='create'),
    path('<int:pk>/move/', views.deal_move, name='move'),
    path('<int:pk>/edit/', views.deal_update, name='update'),
    path('<int:pk>/delete/', views.deal_delete, name='delete'),
]

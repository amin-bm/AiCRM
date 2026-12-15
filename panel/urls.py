from django.urls import path

from . import views

app_name = 'panel'

urlpatterns = [
    path('', views.panel_dashboard, name='dashboard'),
    path('team/', views.panel_team, name='team'),
    path('team/add/', views.team_add, name='add'),
    path('team/<int:pk>/', views.panel_employee, name='employee'),
    path('team/<int:pk>/approve/', views.team_approve, name='approve'),
    path('team/<int:pk>/status/', views.team_status, name='status'),
    path('team/<int:pk>/code/', views.team_regen_code, name='code'),
    path('team/<int:pk>/edit/', views.team_edit, name='edit'),
    path('board/', views.panel_board, name='board'),
    path('deals/<int:pk>/move/', views.deal_move, name='move'),
    path('deals/<int:pk>/score/', views.deal_score, name='score'),
    path('deals/<int:pk>/score/<int:score_pk>/delete/', views.score_delete, name='score-delete'),
    path('deals/<int:pk>/assign/', views.deal_assign, name='assign'),
    path('deals/<int:pk>/voice-audit/', views.deal_voice_audit, name='voice-audit'),
    path('tasks/', views.panel_tasks, name='tasks'),
    path('tasks/create/', views.panel_task_create, name='task-create'),
    path('tasks/<int:pk>/assign/', views.task_assign, name='task-assign'),
    path('tasks/<int:pk>/comment/', views.task_comment, name='task-comment'),
    path('scores/', views.panel_scores, name='scores'),
]

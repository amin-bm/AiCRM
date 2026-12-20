# -*- coding: utf-8 -*-
from django.urls import path

from . import views

app_name = 'finreports'

urlpatterns = [
    path('', views.hub, name='hub'),
    path('trial-balance/', views.trial_balance, name='trial_balance'),
    path('account-ledger/', views.account_ledger_view, name='account_ledger'),
    path('journal/', views.journal_view, name='journal'),
    path('cash-bank/', views.cash_bank_view, name='cash_bank'),
    path('pnl/', views.pnl, name='pnl'),
    path('balance-sheet/', views.balance_sheet, name='balance_sheet'),
    path('stock-value/', views.stock_value, name='stock_value'),
    path('stock-recon/', views.stock_recon, name='stock_recon'),
    path('party-ledger/', views.party_ledger_view, name='party_ledger'),
]

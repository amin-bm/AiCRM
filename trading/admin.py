# -*- coding: utf-8 -*-
from django.contrib import admin

from .models import Invoice, InvoiceLine, Quote, QuoteLine


class QuoteLineInline(admin.StackedInline):
    model = QuoteLine
    extra = 1


class InvoiceLineInline(admin.StackedInline):
    model = InvoiceLine
    extra = 1


@admin.register(Quote)
class QuoteAdmin(admin.ModelAdmin):
    list_display = ('number', 'customer', 'date', 'status', 'total')
    list_filter = ('status',)
    search_fields = ('number', 'customer__name')
    inlines = [QuoteLineInline]


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ('number', 'customer', 'date', 'status', 'total',
                    'paid_amount', 'voucher')
    list_filter = ('status',)
    search_fields = ('number', 'customer__name')
    inlines = [InvoiceLineInline]

# -*- coding: utf-8 -*-
"""init_company_ledger — آماده‌سازی یک شرکت برای شروع کار با حسابداری.

انجام می‌دهد (idempotent؛ اجرای دوباره چیزی را خراب نمی‌کند):
۱. هشت نقش سیستمی حسابداری را می‌سازد.
۲. چارت حساب‌های پیش‌فرض را فقط اگر شرکت هیچ حسابی ندارد درج می‌کند.
۳. نقش‌های پیش‌فرض اشخاص و تنظیمات اولیهٔ شرکت را می‌سازد.

نمونه اجرا:
    python manage.py init_company_ledger --company 1
    python manage.py init_company_ledger --all
"""
from django.core.management.base import BaseCommand, CommandError

from companies.models import Company

from ...chart import seed_chart
from ...models import Account, LedgerSetting, PartyRole
from ...permissions import seed_system_roles


class Command(BaseCommand):
    help = 'آماده‌سازی نقش‌ها، کدینگ حساب‌ها و تنظیمات اولیهٔ حسابداری برای شرکت(ها).'

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument('--company', type=int, help='شناسهٔ شرکت')
        group.add_argument('--all', action='store_true', help='همهٔ شرکت‌ها')

    def handle(self, *args, **options):
        if options['all']:
            companies = list(Company.objects.all())
        else:
            company = Company.objects.filter(pk=options['company']).first()
            if company is None:
                raise CommandError(f'شرکتی با شناسهٔ {options["company"]} پیدا نشد.')
            companies = [company]

        if not companies:
            raise CommandError('هیچ شرکتی در سیستم وجود ندارد.')

        for company in companies:
            self._prepare(company)

    def _prepare(self, company):
        roles = seed_system_roles(company)
        had_accounts = company.accounts.exists()
        chart_created, _ = seed_chart(company) if not had_accounts else (0, 'exists')
        self._seed_party_roles()
        self._ensure_cheque_accounts(company)
        self._seed_settings(company)

        self.stdout.write(self.style.SUCCESS(
            f'✓ {company.name}: '
            f'{len(roles)} نقش سیستمی جدید، '
            f'{"چارت حساب‌ها از قبل موجود بود" if had_accounts else f"{chart_created} حساب ساخته شد"}، '
            'نقش‌های اشخاص و تنظیمات آماده است.'
        ))

    def _seed_party_roles(self):
        for code, name in [('customer', 'مشتری'), ('supplier', 'فروشنده'),
                           ('employee', 'کارمند'), ('partner', 'شریک'),
                           ('other', 'سایر')]:
            PartyRole.objects.get_or_create(code=code, defaults={'name': name})

    def _ensure_cheque_accounts(self, company):
        """حساب‌های اسناد چک (۱۲۰۲ دریافتنی / ۲۱۰۴ پرداختنی) را تضمین می‌کند.

        برای شرکت‌هایی که چارتشان پیش از اضافه‌شدن این کدها ساخته شده،
        ``seed_chart`` دوباره اجرا نمی‌شود؛ این متد آن‌ها را جبران می‌کند.
        """
        specs = [
            ('11', '1202', 'اسناد دریافتنی (چک‌های در جریان وصول)',
             Account.Type.ASSET, Account.Nature.DEBIT),
            ('21', '2104', 'اسناد پرداختنی (چک‌های در جریان پرداخت)',
             Account.Type.LIABILITY, Account.Nature.CREDIT),
        ]
        for parent_code, code, name, atype, nature in specs:
            if company.accounts.filter(code=code).exists():
                continue
            parent = company.accounts.filter(code=parent_code).first()
            company.accounts.create(code=code, name=name, type=atype, nature=nature, parent=parent)

    def _seed_settings(self, company):
        setting, _ = LedgerSetting.objects.get_or_create(company=company)
        updates = {}
        by_code = {a.code: a for a in company.accounts.all()}
        mapping = {
            'ar_account': '1201', 'ap_account': '2101',
            'cheques_receiving_account': '1202', 'cheques_payable_account': '2104',
            'sales_account': '4101', 'purchase_account': '1203',
            'cogs_account': '5101', 'inventory_account': '1203',
            'vat_output_account': '2103', 'vat_input_account': '1204',
            'closing_account': '3901',
        }
        for field, code in mapping.items():
            account = by_code.get(code)
            if account is not None and getattr(setting, field) is None:
                updates[field] = account
        if updates:
            for field, value in updates.items():
                setattr(setting, field, value)
            setting.save(update_fields=list(updates))

# -*- coding: utf-8 -*-
"""post_missing_vouchers — بستن حلقهٔ «انبار ← دفتر» برای داده‌های قدیمی

اسناد انباری از نسخهٔ ۰۰۰۵ به بعد، هم سند حسابداریِ FINAL می‌گیرند و هم
تراکنش‌های انباری‌شان (``StockMovement.voucher``) به آن سند گره می‌خورد.
برای رکوردهایی که **قبل** از این تغییر ایجاد شده‌اند این گره جا نیفتاده و
«مغایرت‌گیری انبار با دفتر» (``finreports.stockrecon``) آن‌ها را «بی‌سند»
می‌شمارد؛ یعنی سند صادر شده ولی ``unposted`` هرگز صفر نمی‌شود.

این دستور همان کار را برای گذشته انجام می‌دهد (کاملاً idempotent):

۱. سند انبارِ تأییدشده که ``voucher`` دارد ولی تراکنش‌هایش گره نخورده‌اند
   → فقط گره زده می‌شوند (سند دوم ساخته نمی‌شود).
۲. سند انبارِ تأییدشده بدون ``voucher`` → سند FINAL برایش صادر و گره زده می‌شود.
۳. انبارگردانیِ اعمال‌شده بدون ``voucher`` → سند تعدیل FINAL صادر می‌شود.

نمونه اجرا:
    python manage.py post_missing_vouchers --company 1
    python manage.py post_missing_vouchers --all --dry-run
    python manage.py post_missing_vouchers --company 1 --user admin
"""
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from companies.models import Company

from ...models import StockCount, StockMovement, WarehouseDoc
from ...services.posting import _link_movements, post_count_voucher, post_doc_voucher
from ...services.stock import get_settings


def _unlinked(company, source, model):
    """تراکنش‌های یک منبعِ انباری که هنوز به سندی گره نخورده‌اند."""
    ct = ContentType.objects.get_for_model(model)
    return StockMovement.objects.filter(
        company=company, source_content_type=ct,
        source_object_id=str(source.pk), voucher__isnull=True).count()


class Command(BaseCommand):
    help = ('سند حسابداریِ جاافتادهٔ اسناد/انبارگردانی‌های قدیمی را صادر و '
            'تراکنش‌های انبار را به سند گره می‌زند.')

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument('--company', type=int, help='شناسهٔ شرکت')
        group.add_argument('--all', action='store_true', help='همهٔ شرکت‌ها')
        parser.add_argument('--user', help='نام کاربریِ ثبت‌کنندهٔ سند (پیش‌فرض: سامانه)')
        parser.add_argument('--dry-run', action='store_true',
                            help='فقط گزارش بدهد؛ چیزی ننویسد')

    def handle(self, *args, **options):
        if options['all']:
            companies = list(Company.objects.order_by('id'))
        else:
            companies = [Company.objects.get(pk=options['company'])]

        user = None
        if options['user']:
            user = get_user_model().objects.filter(
                username=options['user']).first()
            if user is None:
                raise CommandError(f'کاربری به نام «{options["user"]}» پیدا نشد.')

        totals = {'linked': 0, 'posted': 0, 'nothing': 0, 'errors': 0}
        for company in companies:
            settings = get_settings(company)
            if not getattr(settings, 'auto_voucher', True):
                self.stdout.write(self.style.WARNING(
                    f'{company.name}: «سند خودکار» خاموش است؛ چیزی صادر نمی‌کنم.'))
                continue
            self._company(company, user, options['dry_run'], totals)

        self.stdout.write('—' * 24)
        self.stdout.write(
            f'گره‌خورده: {totals["linked"]} | سند صادرشده: {totals["posted"]} | '
            f'بدون اثر: {totals["nothing"]} | خطا: {totals["errors"]}')

    def _company(self, company, user, dry_run, totals):
        for doc in (WarehouseDoc.objects
                    .filter(company=company, status=WarehouseDoc.Status.APPROVED)
                    .order_by('id')):
            pending = _unlinked(company, doc, WarehouseDoc)
            if not pending:
                continue
            if dry_run:
                self.stdout.write(f'[فرضی] سند انبار {doc} — {pending} تراکنش بی‌سند')
                totals['linked'] += pending
                continue
            try:
                if doc.voucher_id:
                    _link_movements(doc, doc.voucher, company)
                else:
                    voucher = post_doc_voucher(doc, user)
                    if voucher is None:
                        totals['nothing'] += 1
                        continue
                    self.stdout.write(f'{doc} → سند {voucher.number}')
                    totals['posted'] += 1
                    continue
                self.stdout.write(f'{doc} — {pending} تراکنش به سند {doc.voucher.number} گره خورد')
                totals['linked'] += pending
            except ValidationError as exc:
                totals['errors'] += 1
                self.stderr.write(self.style.ERROR(f'{doc}: {exc.message}'))

        for count in (StockCount.objects
                      .filter(company=company, status=StockCount.Status.APPROVED)
                      .order_by('id')):
            pending = _unlinked(company, count, StockCount)
            if not pending:
                continue
            if dry_run:
                self.stdout.write(f'[فرضی] انبارگردانی {count} — {pending} تراکنش بی‌سند')
                totals['linked'] += pending
                continue
            try:
                voucher = post_count_voucher(count, user)
                if voucher is None:
                    totals['nothing'] += 1
                    continue
                self.stdout.write(f'{count} → سند {voucher.number}')
                totals['posted'] += 1
            except ValidationError as exc:
                totals['errors'] += 1
                self.stderr.write(self.style.ERROR(f'{count}: {exc.message}'))

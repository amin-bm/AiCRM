# -*- coding: utf-8 -*-
from django.core.management.base import BaseCommand
from django.utils import timezone

from companies.models import Company
from contacts.models import Contact
from deals.models import Deal
from tasks.models import Task


class Command(BaseCommand):
    help = 'ساخت داده‌های نمونه برای نمایش امکانات AiCRM'

    def handle(self, *args, **options):
        if Company.objects.exists() or Contact.objects.exists():
            self.stdout.write(self.style.WARNING('داده‌های نمونه از قبل وجود دارند؛ چیزی ساخته نشد.'))
            return

        today = timezone.localdate()

        companies_data = [
            ('داده‌پرداز آرش', 'فناوری اطلاعات', 'تهران', 'https://arash-data.example.com'),
            ('گروه صنعتی نور', 'فولاد و معدن', 'اصفهان', ''),
            ('داروسازی شفا', 'دارویی', 'شیراز', 'https://shafa-pharma.example.com'),
            ('لجستیک رانا', 'حمل‌ونقل', 'تبریز', ''),
            ('گردشگری سفر نوین', 'گردشگری', 'مشهد', 'https://safarnovin.example.com'),
            ('ابر و داده', 'رایانش ابری', 'تهران', 'https://aboodadeh.example.com'),
        ]
        companies = [
            Company.objects.create(name=n, industry=i, city=c, website=w)
            for n, i, c, w in companies_data
        ]

        contacts_data = [
            ('سارا', 'محمدی', 'مدیر خرید', 0, 's.mohammadi@arash-data.example.com', '021-88776655'),
            ('امیرحسین', 'کرمی', 'مدیرعامل', 1, 'a.karimi@noorgroup.example.com', '031-32244556'),
            ('نگار', 'سلیمانی', 'مدیر مالی', 2, 'n.soleimani@shafa.example.com', '071-33566778'),
            ('محمدصادق', 'رحیمی', 'مدیر فناوری اطلاعات', 5, 's.rahimi@aboodadeh.example.com', '021-91002233'),
            ('الهام', 'قاسمی', 'مدیر بازرگانی', 3, 'e.ghasemi@rana-logistics.example.com', '041-33778899'),
            ('رضا', 'فلاح', 'مدیر تدارکات', 4, 'r.fallah@safarnovin.example.com', '051-37665544'),
            ('مریم', 'برزگر', 'کارشناس ارشد خرید', 0, 'm.barzegar@arash-data.example.com', '021-88776656'),
            ('کیان', 'رستمی', 'مدیر فروش', 5, 'k.rostami@aboodadeh.example.com', '021-91002234'),
            ('شیما', 'انصاری', 'مدیر بازاریابی', 2, 'sh.ansari@shafa.example.com', '071-33566779'),
            ('پویا', 'شریفی', 'مدیر پروژه', 1, 'p.sharifi@noorgroup.example.com', '031-32244557'),
        ]
        contacts = [
            Contact.objects.create(
                first_name=f, last_name=l, position=p, company=companies[ci], email=e, phone=ph
            )
            for f, l, p, ci, e, ph in contacts_data
        ]

        deals_data = [
            ('راه‌اندازی سامانه CRM یکپارچه', 0, 0, 480_000_000, 'proposal', 30),
            ('لایسنس سازمانی نرم‌افزار انبار', 1, 9, 750_000_000, 'negotiation', 45),
            ('قرارداد پشتیبانی سالانه', 2, 2, 220_000_000, 'won', -10),
            ('بهینه‌سازی ناوگان حمل‌ونقل', 3, 4, 390_000_000, 'contacted', 60),
            ('ارتقای زیرساخت ابری', 5, 3, 610_000_000, 'lead', 90),
            ('سامانه مدیریت مشتریان واحد فروش', 5, 7, 275_000_000, 'proposal', 21),
            ('طراحی هویت بصری و وب‌سایت', 4, 5, 95_000_000, 'won', -20),
            ('تهیه گزارش مالی سه‌ماهه', 2, 8, 130_000_000, 'lost', -5),
            ('استقرار سیستم حضور و غیاب', 1, 1, 185_000_000, 'lead', 75),
            ('قرارداد توسعه اپلیکیشن موبایل', 0, 6, 540_000_000, 'negotiation', 40),
            ('بازآموزی تیم فروش', 4, 5, 60_000_000, 'contacted', 25),
            ('راه‌اندازی اتاق داده مجازی', 5, 3, 830_000_000, 'proposal', 50),
            ('مشاوره حرکت به سمت هوش مصنوعی', 1, 9, 320_000_000, 'lead', 120),
            ('تمدید قرارداد نگهداری', 2, 2, 150_000_000, 'won', -3),
        ]
        stage_counters = {}
        for title, ci, coi, value, stage, close_offset in deals_data:
            order = stage_counters.get(stage, 0)
            stage_counters[stage] = order + 1
            Deal.objects.create(
                title=title,
                company=companies[ci],
                contact=contacts[coi],
                value=value,
                stage=stage,
                expected_close=today + timezone.timedelta(days=close_offset),
                order=order,
            )

        tasks_data = [
            ('تماس پیگیری با سرکار خانم محمدی', 1, 'high', False, 0, 0),
            ('ارسال پیش‌فاکتور به گروه صنعتی نور', 0, 'high', False, 9, 1),
            ('آماده‌سازی ارائه برای جلسه بعدی', 3, 'medium', False, 7, 5),
            ('پیگیری پرداخت پیش‌فاکتور پشتیبانی', -2, 'high', False, 2, 2),
            ('به‌روزرسانی اطلاعات شرکت‌ها', None, 'low', False, None, None),
            ('تماس با آقای رستمی برای دمو محصول', 0, 'medium', False, 7, 5),
            ('بایگانی قرارداد امضاشده', -5, 'low', True, None, 6),
            ('جلسه توجیهی شروع پروژه', 5, 'medium', False, 3, 11),
            ('جمع‌بندی بازخورد مشتریان راضی', 10, 'low', False, None, None),
            ('یادآوری تمدید لایسنس داروسازی شفا', 2, 'medium', False, 2, None),
        ]
        all_deals = list(Deal.objects.order_by('pk'))
        for title, due_offset, priority, done, coi, di in tasks_data:
            Task.objects.create(
                title=title,
                due_date=today + timezone.timedelta(days=due_offset) if due_offset is not None else None,
                priority=priority,
                done=done,
                contact=contacts[coi] if coi is not None else None,
                deal=all_deals[di] if di is not None else None,
            )

        self.stdout.write(self.style.SUCCESS(
            f'داده‌های نمونه ساخته شد: {len(companies)} شرکت، {len(contacts)} مشتری، '
            f'{len(deals_data)} معامله، {len(tasks_data)} وظیفه.'
        ))

# -*- coding: utf-8 -*-
"""داده‌های نمونه + کاربران دمو (چندشرکتی) + تفکیک تنانت.

این دستور **idempotent** است: اگر داده‌ها از قبل وجود دارند بازسازی نمی‌شوند،
فقط موارد جاافتاده را تکمیل می‌کند (کاربران دمو، عضویت‌ها، tenantها).
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.utils import timezone

from accounts.models import CompanyMember, Role, Status
from companies.models import Company
from contacts.models import Contact
from deals.models import Deal
from tasks.models import Task

DEMO_PASSWORD = 'Demo1234!'
ADMIN_PASSWORD = 'admin12345'

# هر کاربر دمو: (username, نام, نام‌خانوادگی, [(نام شرکت، نقش), ...])
DEMO_USERS = [
    ('manager.arash', 'آرش', 'مدیر', [
        ('داده‌پرداز آرش', Role.MANAGER),
        ('گروه صنعتی نور', Role.MANAGER),          # مدیرِ دو شرکت → سوییچر
    ]),
    ('manager.nour', 'نور', 'مدیر', [
        ('داروسازی شفا', Role.MANAGER),
    ]),
    ('sara.sales', 'سارا', 'فروشنده', [
        ('داده‌پرداز آرش', Role.EMPLOYEE),
        ('داروسازی شفا', Role.EMPLOYEE),           # کارمندِ دو شرکت → سوییچر
    ]),
    ('ali.ops', 'علی', 'عملیات', [
        ('داده‌پرداز آرش', Role.EMPLOYEE),
    ]),
    ('morteza.qa', 'مرتضی', 'کنترل کیفیت', [
        ('گروه صنعتی نور', Role.EMPLOYEE),
    ]),
]

# کارتابل‌های هر شرکت به چه فروشنده‌ای سپرده شوند (برای داده‌های بی‌مسئول)
OWNER_BY_COMPANY = {
    'داده‌پرداز آرش': 'sara.sales',
    'گروه صنعتی نور': 'morteza.qa',
    'داروسازی شفا': 'sara.sales',
}


class Command(BaseCommand):
    help = 'داده‌های نمونه + کاربران دمو (چندشرکتی) و تفکیک تنانت'

    def handle(self, *args, **options):
        today = timezone.localdate()
        companies = self._ensure_companies()
        contacts = self._ensure_contacts(companies)
        deals = self._ensure_deals(today, companies, contacts)
        self._ensure_tasks(today, companies, contacts, deals)
        users = self._ensure_demo_users()
        self._ensure_memberships(users, companies)
        self._apply_tenants(users)
        self._report()

    # ------------------------------------------------------------- شرکت‌ها

    def _ensure_companies(self):
        companies_data = [
            ('داده‌پرداز آرش', 'فناوری اطلاعات', 'تهران', 'https://arash-data.example.com'),
            ('گروه صنعتی نور', 'فولاد و معدن', 'اصفهان', ''),
            ('داروسازی شفا', 'دارویی', 'شیراز', 'https://shafa-pharma.example.com'),
            ('لجستیک رانا', 'حمل‌ونقل', 'تبریز', ''),
            ('گردشگری سفر نوین', 'گردشگری', 'مشهد', 'https://safarnovin.example.com'),
            ('ابر و داده', 'رایانش ابری', 'تهران', 'https://aboodadeh.example.com'),
        ]
        if not Company.objects.exists():
            for n, i, c, w in companies_data:
                Company.objects.create(name=n, industry=i, city=c, website=w)
        return {c.name: c for c in Company.objects.all()}

    # -------------------------------------------------------------- مشتری‌ها

    def _ensure_contacts(self, companies):
        contacts_data = [
            ('سارا', 'محمدی', 'مدیر خرید', 'داده‌پرداز آرش', 's.mohammadi@arash-data.example.com', '021-88776655'),
            ('امیرحسین', 'کرمی', 'مدیرعامل', 'گروه صنعتی نور', 'a.karimi@noorgroup.example.com', '031-32244556'),
            ('نگار', 'سلیمانی', 'مدیر مالی', 'داروسازی شفا', 'n.soleimani@shafa.example.com', '071-33566778'),
            ('محمدصادق', 'رحیمی', 'مدیر فناوری اطلاعات', 'ابر و داده', 's.rahimi@aboodadeh.example.com', '021-91002233'),
            ('الهام', 'قاسمی', 'مدیر بازرگانی', 'لجستیک رانا', 'e.ghasemi@rana-logistics.example.com', '041-33778899'),
            ('رضا', 'فلاح', 'مدیر تدارکات', 'گردشگری سفر نوین', 'r.fallah@safarnovin.example.com', '051-37665544'),
            ('مریم', 'برزگر', 'کارشناس ارشد خرید', 'داده‌پرداز آرش', 'm.barzegar@arash-data.example.com', '021-88776656'),
            ('کیان', 'رستمی', 'مدیر فروش', 'ابر و داده', 'k.rostami@aboodadeh.example.com', '021-91002234'),
            ('شیما', 'انصاری', 'مدیر بازاریابی', 'داروسازی شفا', 'sh.ansari@shafa.example.com', '071-33566779'),
            ('پویا', 'شریفی', 'مدیر پروژه', 'گروه صنعتی نور', 'p.sharifi@noorgroup.example.com', '031-32244557'),
        ]
        if not Contact.objects.exists():
            for f, l, p, cname, e, ph in contacts_data:
                Contact.objects.create(
                    first_name=f, last_name=l, position=p,
                    company=companies.get(cname), email=e, phone=ph,
                )
        return {(c.first_name, c.last_name): c for c in Contact.objects.all()}

    # -------------------------------------------------------------- کارتابل‌ها

    def _ensure_deals(self, today, companies, contacts):
        deals_data = [
            ('راه‌اندازی سامانه CRM یکپارچه', 'داده‌پرداز آرش', ('سارا', 'محمدی'), 480_000_000, 'proposal', 30),
            ('لایسنس سازمانی نرم‌افزار انبار', 'گروه صنعتی نور', ('امیرحسین', 'کرمی'), 750_000_000, 'negotiation', 45),
            ('قرارداد پشتیبانی سالانه', 'داروسازی شفا', ('نگار', 'سلیمانی'), 220_000_000, 'won', -10),
            ('بهینه‌سازی ناوگان حمل‌ونقل', 'لجستیک رانا', ('الهام', 'قاسمی'), 390_000_000, 'contacted', 60),
            ('ارتقای زیرساخت ابری', 'ابر و داده', ('محمدصادق', 'رحیمی'), 610_000_000, 'lead', 90),
            ('سامانه مدیریت مشتریان واحد فروش', 'ابر و داده', ('کیان', 'رستمی'), 275_000_000, 'proposal', 21),
            ('طراحی هویت بصری و وب‌سایت', 'گردشگری سفر نوین', ('رضا', 'فلاح'), 95_000_000, 'won', -20),
            ('تهیه گزارش مالی سه‌ماهه', 'داروسازی شفا', ('شیما', 'انصاری'), 130_000_000, 'lost', -5),
            ('استقرار سیستم حضور و غیاب', 'گروه صنعتی نور', ('امیرحسین', 'کرمی'), 185_000_000, 'lead', 75),
            ('قرارداد توسعه اپلیکیشن موبایل', 'داده‌پرداز آرش', ('مریم', 'برزگر'), 540_000_000, 'negotiation', 40),
            ('بازآموزی تیم فروش', 'گردشگری سفر نوین', ('رضا', 'فلاح'), 60_000_000, 'contacted', 25),
            ('راه‌اندازی اتاق داده مجازی', 'ابر و داده', ('محمدصادق', 'رحیمی'), 830_000_000, 'proposal', 50),
            ('مشاوره حرکت به سمت هوش مصنوعی', 'گروه صنعتی نور', ('پویا', 'شریفی'), 320_000_000, 'lead', 120),
            ('تمدید قرارداد نگهداری', 'داروسازی شفا', ('نگار', 'سلیمانی'), 150_000_000, 'won', -3),
        ]
        if not Deal.objects.exists():
            stage_counters = {}
            for title, cname, contact_key, value, stage, close_offset in deals_data:
                order = stage_counters.get(stage, 0)
                stage_counters[stage] = order + 1
                Deal.objects.create(
                    title=title,
                    company=companies.get(cname),
                    contact=contacts.get(contact_key),
                    value=value,
                    stage=stage,
                    expected_close=today + timezone.timedelta(days=close_offset),
                    order=order,
                )
        return {d.title: d for d in Deal.objects.select_related('company', 'contact')}

    # ----------------------------------------------------------------- وظایف

    def _ensure_tasks(self, today, companies, contacts, deals):
        tasks_data = [
            ('تماس پیگیری با سرکار خانم محمدی', 1, 'high', False, ('سارا', 'محمدی'), 'راه‌اندازی سامانه CRM یکپارچه'),
            ('ارسال پیش‌فاکتور به گروه صنعتی نور', 0, 'high', False, ('امیرحسین', 'کرمی'), 'لایسنس سازمانی نرم‌افزار انبار'),
            ('آماده‌سازی ارائه برای جلسه بعدی', 3, 'medium', False, ('الهام', 'قاسمی'), 'بهینه‌سازی ناوگان حمل‌ونقل'),
            ('پیگیری پرداخت پیش‌فاکتور پشتیبانی', -2, 'high', False, ('نگار', 'سلیمانی'), 'قرارداد پشتیبانی سالانه'),
            ('به‌روزرسانی اطلاعات شرکت‌ها', None, 'low', False, None, None),
            ('تماس با آقای رستمی برای دمو محصول', 0, 'medium', False, ('کیان', 'رستمی'), 'سامانه مدیریت مشتریان واحد فروش'),
            ('بایگانی قرارداد امضاشده', -5, 'low', True, None, 'طراحی هویت بصری و وب‌سایت'),
            ('جلسه توجیهی شروع پروژه', 5, 'medium', False, ('محمدصادق', 'رحیمی'), 'راه‌اندازی اتاق داده مجازی'),
            ('جمع‌بندی بازخورد مشتریان راضی', 10, 'low', False, None, None),
            ('یادآوری تمدید لایسنس داروسازی شفا', 2, 'medium', False, ('نگار', 'سلیمانی'), 'تمدید قرارداد نگهداری'),
        ]
        if not Task.objects.exists():
            for title, due_offset, priority, done, contact_key, deal_title in tasks_data:
                Task.objects.create(
                    title=title,
                    due_date=today + timezone.timedelta(days=due_offset) if due_offset is not None else None,
                    priority=priority,
                    done=done,
                    contact=contacts.get(contact_key) if contact_key else None,
                    deal=deals.get(deal_title) if deal_title else None,
                )

    # ------------------------------------------------------------ کاربران دمو

    def _ensure_demo_users(self):
        users = {}
        admin, created = User.objects.get_or_create(
            username='admin',
            defaults={'is_superuser': True, 'is_staff': True, 'first_name': 'ادمین'},
        )
        if created:
            admin.set_password(ADMIN_PASSWORD)
            admin.save()
        users['admin'] = admin

        for username, first, last, _memberships in DEMO_USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={'first_name': first, 'last_name': last,
                          'email': f'{username}@example.com'},
            )
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save()
            users[username] = user
        return users

    def _ensure_memberships(self, users, companies):
        for username, _first, _last, memberships in DEMO_USERS:
            user = users[username]
            for company_name, role in memberships:
                company = companies.get(company_name)
                if company is None:
                    continue
                CompanyMember.objects.get_or_create(
                    user=user, company=company,
                    defaults={
                        'role': role, 'status': Status.ACTIVE,
                        'approved_by': user, 'approved_at': timezone.now(),
                    },
                )
                # مدیر دمو = owner شرکت (اگر خالی است)
                if role == Role.MANAGER and company.owner_id is None:
                    company.owner = user
                    company.save(update_fields=['owner'])

    # ------------------------------------------------------- تنانت و مالکیت‌ها

    def _apply_tenants(self, users):
        """داده‌های موجود را با تنانت/مالک دمو هم‌راستا می‌کند (idempotent).

        - هر کارتابل متعلق به «شرکتِ خودش» (تنانت = شرکت مشتریِ همان ردیف).
        - کارتابل‌های بی‌مسئولِ شرکت‌های دمو به فروشندهٔ دمو واگذار می‌شوند.
        - مشتری‌ها: تنانت = شرکتِ مشتریِ همان ردیف؛ اگر شرکت نداشت، از
          کارتابلِ ارجاع‌دهنده. مشتری‌های بی‌نشان فقط سوپرکاربر می‌بیند.
        - وظایف: تنانت از کارتابل، و اگر نبود از مشتریِ وابسته؛ مسئولِ وظیفه
          = مسئول کارتابل. این ترتیب باعث می‌شود با «سوییچ شرکت» فهرست‌ها عوض شوند.
        """
        for deal in Deal.objects.select_related('company').all():
            changed = False
            if deal.tenant_id is None and deal.company_id:
                deal.tenant = deal.company
                changed = True
            if deal.owner_id is None and deal.company_id:
                username = OWNER_BY_COMPANY.get(deal.company.name)
                target = users.get(username) if username else None
                if target is not None:
                    deal.owner = target
                    changed = True
            if changed:
                deal.save()

        # مشتری‌ها: همان قاعدهٔ کارتابل‌ها (تنانت = شرکت مشتریِ ردیف).
        for contact in Contact.objects.select_related('company').filter(tenant__isnull=True):
            if contact.company_id:
                contact.tenant_id = contact.company_id
                contact.save(update_fields=['tenant'])
            else:
                # بی‌شرکت: از کارتابل‌هایی که به این مشتری ارجاع داده‌اند.
                tenant_id = (
                    Deal.objects.filter(contact=contact)
                    .exclude(tenant__isnull=True)
                    .values_list('tenant_id', flat=True)
                    .first()
                )
                if tenant_id:
                    contact.tenant_id = tenant_id
                    contact.save(update_fields=['tenant'])

        for task in Task.objects.select_related('deal', 'contact').all():
            changed = False
            if task.tenant_id is None:
                if task.deal_id and task.deal.tenant_id:
                    task.tenant = task.deal.tenant
                    changed = True
                elif task.contact_id and task.contact.tenant_id:
                    task.tenant = task.contact.tenant
                    changed = True
            if task.assignee_id is None and task.deal_id and task.deal.owner_id:
                task.assignee_id = task.deal.owner_id
                changed = True
            if changed:
                task.save()

    # ------------------------------------------------------------------ گزارش

    def _report(self):
        self.stdout.write(self.style.SUCCESS('داده‌های نمونه و کاربران دمو آماده‌اند.'))
        self.stdout.write(
            f'  شرکت‌ها: {Company.objects.count()} | مشتری‌ها: {Contact.objects.count()} | '
            f'کارتابل‌ها: {Deal.objects.count()} | وظایف: {Task.objects.count()} | '
            f'عضویت‌ها: {CompanyMember.objects.count()} | '
            f'کارتابل‌های تنانت‌دار: {Deal.objects.exclude(tenant__isnull=True).count()}'
        )
        self.stdout.write(self.style.MIGRATE_HEADING('کاربران دمو:'))
        self.stdout.write(f'  admin / {ADMIN_PASSWORD}  (سوپرکاربر — همهٔ شرکت‌ها)')
        for username, first, last, memberships in DEMO_USERS:
            where = ' + '.join(f'{c}({dict(Role.choices)[r]})' for c, r in memberships)
            self.stdout.write(f'  {username} / {DEMO_PASSWORD}  — {first} {last}: {where}')

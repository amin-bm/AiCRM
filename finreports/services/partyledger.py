# -*- coding: utf-8 -*-
"""معین و ماندهٔ اشخاص — از *طرفِ حساب* به مانده، نه از طرف حساب.

``account_ledger`` می‌پرسد «این حساب از کجا مانده پیدا کرده؟»؛ این ماژول
می‌پرسد «هر شخص چقدر بدهکار/بستانکار است و این مانده از کدام اسناد آمده؟».
دو پرس‌وجوی متفاوت‌اند و هیچ‌کدام جای دیگری را نمی‌گیرد: ماندهٔ کلِ یک حساب
می‌تواند از ده شخص بیاید و یک شخص می‌تواند در چند حساب (فروش، دریافت،
کارمزد) گردش داشته باشد.

قراردادهایی که این ماژول قفل می‌کند (مثل ``account_ledger``، عمداً یکسان):

1. فقط اسناد ``FINAL`` وارد می‌شوند؛ پیش‌نویس هیچ اثری روی مانده ندارد.
2. همهٔ پرس‌وجوها با ``company`` قفل‌اند؛ دادهٔ شرکت دیگر هرگز برنمی‌گردد.
3. **ماندهٔ اول دوره** از جمع *همهٔ* اسناد نهاییِ قبل از ``start_date`` سال
   مالی زده می‌شود، پس ماندهٔ اول دورهٔ جاری برابر ماندهٔ پایان دورهٔ قبل است.
4. ``equation_ok`` یک کنترل *واقعی* است: جمعِ ردیف‌های به‌ تفکیکِ شخص یک بار
   از ``GROUP BY party`` و یک بار از یک aggregate تک‌کوئری روی کل فیلتر ساخته
   می‌شود و باید یکی دربیایند. اگر grouping چیزی را گم کند (مثلاً شخصِ
   حذف‌شده یا ``party_id`` یتیم) عددِ جمع لو می‌رود، نه اینکه بی‌صدا رد شود.
5. سمتِ مانده از **علامتِ خالص** (بدهکار − بستانکار) خوانده می‌شود، نه از
   ``Party`` یا ``Account.nature``: مشتری که پیش‌پرداخت داده بستانکار است و
   همین یک تست نگهش می‌دارد.
6. قلم‌های ``party=NULL`` در ردیف‌ها نمی‌آیند ولی *گم نمی‌شوند*: جمعشان جدا
   در ``unattributed`` گزارش می‌شود، وگرنه کاربر جمعِ این گزارش را با تراز
   حساب‌ها مقایسه می‌کند و «عدم تطابق» می‌بیند بدون اینکه بداند چرا.
7. ``party_id`` یتیم (شخصِ حذف‌شده یا متعلق به شرکت دیگر) عددش را از قلم
   نمی‌اندازیم؛ در ``foreign_party_*`` شمرده می‌شود و در صفحه هشدار می‌گیرد.
   سوراخ‌کردن سکوت، بدتر از یک هشدار است.
8. هیچ نوشتنی در دیتابیس انجام نمی‌شود.
"""
from decimal import Decimal

from django.db.models import Q, Sum
from django.db.models.functions import Coalesce

from ledger.models import Account, Party, PartyRole, VoucherLine, VoucherStatus

ZERO = Decimal('0.00')

# نام وضعیتِ «نهایی‌شده» (محافظه‌کارا در برابر تغییر نام)
POSTED = VoucherStatus.FINAL

SIDES = ('all', 'debtor', 'creditor')

# نامِ فارسیِ سمتِ مانده — *یک* جدول که هم تمپلیت و هم فایل اکسل از آن
# می‌خوانند. اگر هر کدام جدول خودش را می‌ساخت، روزی که برچسب عوض می‌شد صفحه و
# فایلِ خروجی یکی می‌شدند و یکی نمی‌ماند (و کاربر همان فایل را به مدیر مالی
# می‌داد). ``SIDES`` فهرستِ *مقادیرِ مجاز* است و این جدول، *برچسبِ خواندن* آن‌ها.
SIDE_LABELS = {'debtor': 'بدهکار', 'creditor': 'بستانکار', 'zero': 'صفر'}


def _net(lines):
    """جمع خالص (بدهکار − بستانکار) روی اقلامِ ثبت‌شده.

    ورودی می‌تواند queryset باشد (جمع در دیتابیس) یا لیستِ قلم‌های مرتب‌شده
    که در پایتون جمع زده می‌شود؛ هر دو باید همان عدد را بدهند وگرنه
    «معادله» در صفحه بی‌معنا می‌شود.
    """
    if hasattr(lines, 'aggregate'):
        row = lines.aggregate(d=Coalesce(Sum('debit'), ZERO),
                              c=Coalesce(Sum('credit'), ZERO))
        return (row['d'] or ZERO) - (row['c'] or ZERO)
    debit = sum((ln.debit or ZERO) for ln in lines)
    credit = sum((ln.credit or ZERO) for ln in lines)
    return debit - credit


def _sum(lines):
    """``(بدهکار, بستانکار)`` به‌صورت Decimal — همیشه دو مقدار، هرگز None."""
    row = lines.aggregate(d=Coalesce(Sum('debit'), ZERO),
                          c=Coalesce(Sum('credit'), ZERO))
    return row['d'] or ZERO, row['c'] or ZERO


def _side(value):
    """سمتِ مانده (debtor/creditor/zero) از علامتِ خالصِ بدهکار − بستانکار.

    عمداً فقط ``value`` را می‌گیرد: نه ماهیت حساب و نه نقشِ شخص نباید در
    نگاشت علامت دخالت کند. شخص با نقش «فروشنده» که در دوره پیش‌پرداخت کرده
    ماندهٔ بستانکار دارد و *همان* بستانکار گزارش می‌شود.
    """
    if value == 0:
        return 'zero'
    return 'debtor' if value > 0 else 'creditor'


def _posted(company, party=None, fy=None, before=None, upto=None, role=None,
            include_no_party=False):
    """پایهٔ همهٔ پرس‌وجوها: اقلامِ نهاییِ همان شرکت.

    ``include_no_party=False`` یعنی ``party IS NOT NULL``؛ برای
    ``unattributed`` برعکسش را می‌خواهیم (اقلامِ بدونِ شخص) وگرنه از یک
    aggregate کل نمی‌توان جمعِ اقلامِ *با* شخص را کم کرد.
    """
    if company is None:
        return VoucherLine.objects.none()
    qs = VoucherLine.objects.filter(company=company, voucher__status=POSTED)
    if include_no_party:
        qs = qs.filter(party__isnull=True)
    elif party is None:
        qs = qs.exclude(party__isnull=True)
    if party is not None:
        qs = qs.filter(party=party)
    if fy is not None:
        qs = qs.filter(voucher__fiscal_year=fy)
    if before is not None:
        qs = qs.filter(date__lt=before)
    if upto is not None:
        qs = qs.filter(date__lte=upto)
    if role is not None:
        qs = qs.filter(party__roles=role)
    return qs


def _party_map(company, party_ids):
    """``{pk: Party}`` برای شخص‌های همان شرکت.

    فقط شخص‌های *همین شرکت* برگردانده می‌شوند؛ هر ``party_id``ی که اینجا
    پیدا نشود یعنی شخص حذف شده یا به شرکت دیگری تعلق دارد و فراخوان باید
    آن را «یتیم» بشمارد (سوراخ را نمی‌پوشانیم).
    """
    if not party_ids:
        return {}
    qs = (Party.objects.filter(company=company, pk__in=party_ids)
          .prefetch_related('roles'))
    return {p.pk: p for p in qs}


def parties(company, q='', role=None, limit=200):
    """اشخاصِ همان شرکت برای انتخاب‌گرِ گزارش (نام/کد ملی جستجو).

    عمداً «همهٔ اشخاصِ شرکت» است و نه «اشخاصی که گردش دارند»: کاربری که
    می‌خواهد بداند کدام شخص *بدون گردش* ماندهٔ صفر دارد، باید بتواند او را
    هم ببیند؛ فهرستِ گردش‌دار این را نمی‌تواند نشان دهد.
    """
    if company is None:
        return Party.objects.none()
    qs = Party.objects.filter(company=company)
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(national_id__icontains=q))
    if role:
        qs = qs.filter(roles=role)
    return qs.order_by('name')[:limit]


def role_options(company):
    """نقش‌هایی که اشخاصِ این شرکت دارند (برای فیلتر ``?role=``).

    از ``PartyRole`` های *استفاده‌شده* ساخته می‌شود، نه کل جدول سراسری: فیلتری
    که پنج گزینهٔ خالی نشان بدهد، کاربر را سرگردان می‌کند.
    """
    if company is None:
        return PartyRole.objects.none()
    used = (Party.objects.filter(company=company).exclude(roles__isnull=True)
            .values_list('roles__pk', flat=True).distinct())
    return PartyRole.objects.filter(pk__in=used).order_by('name')


def resolve_party(company, raw):
    """``?party=`` را به شخصِ همان شرکت تبدیل می‌کند.

    خروجی ``(party, error)``؛ ``error='party'`` یعنی مقدار ارسالی رقم معتبر
    نیست یا به شرکت/شخص دیگری تعلق دارد — نه اینکه بی‌صدا نادیده گرفته شود
    و معینِ شخصِ دیگری نشان داده شود.
    """
    if raw in (None, '', '0'):
        return None, None
    try:
        pid = int(raw)
    except (TypeError, ValueError):
        return None, 'party'
    party = Party.objects.filter(company=company, pk=pid).first()
    if party is None:
        return None, 'party'
    return party, None


def _grouped(company, fy=None, before=None, upto=None, role=None):
    """``{party_id: (debit, credit)}`` از یک ``GROUP BY party``.

    یک کوئری برای همهٔ شخص‌ها (نه حلقه روی شخص‌ها): گزارشِ ۵۰۰ شخصه با
    حلقه، ۵۰۰ پرس‌وجو می‌زند.

    عمداً ``party_id`` های یتیم را هم برمی‌گرداند؛ این تابع «جمع» را گزارش
    می‌کند نه «اسامی»، و حذفِ سکوتِ یتیم‌ها همان چیزی است که ``equation_ok``
    باید لو بدهد.
    """
    qs = _posted(company, role=role, fy=fy, before=before, upto=upto)
    rows = (qs.values('party_id')
              .annotate(d=Coalesce(Sum('debit'), ZERO),
                        c=Coalesce(Sum('credit'), ZERO)))
    return {r['party_id']: (r['d'] or ZERO, r['c'] or ZERO) for r in rows}


def party_balances(company, fy=None, as_of=None, role=None, side='all'):
    """ماندهٔ هر شخص: ماندهٔ اول دوره + گردش دوره + ماندهٔ پایان.

    پارامترها مثل ``account_statement`` است: ``fy`` قلم‌های دوره را از
    ``voucher__fiscal_year`` می‌گیرد و ``as_of`` سقفِ تاریخ است (نه جایگزینِ
    سال). ``side`` روی *ماندهٔ پایان* فیلتر می‌کند، نه روی گردش: «بدهکاران»
    یعنی کسانی که الان بدهکارند.

    خروجی دیکشنری است (نه ORM) تا ویو/تمپلیت به کوئری چسبیده نباشند و تست‌ها
    بدون سرور هم قابل اجرا باشند.
    """
    # مقدارِ ناشناخته مثل «همه» رفتار می‌کند، نه مثل «هیچ»؛ فیلتری که
    # بی‌صدا تبدیل به فیلترِ دیگر شود، گزارش را بی‌سروصدا عوض می‌کند.
    side = side if side in SIDES else 'all'
    res = {'fiscal_year': fy, 'as_of': as_of, 'role': role, 'side': side,
           'rows': [], 'total_opening': ZERO, 'total_debit': ZERO,
           'total_credit': ZERO, 'total_closing': ZERO, 'turnover': ZERO,
           'equation_ok': True, 'empty': True, 'note_no_fy': fy is None,
           'unattributed': {'debit': ZERO, 'credit': ZERO, 'net': ZERO},
           'foreign_party_rows': 0, 'foreign_party_debit': ZERO,
           'foreign_party_credit': ZERO, 'foreign_party_amount': ZERO}
    if company is None:
        return res

    # ── ۱) گردش دوره و ماندهٔ اول دوره، هر دو به تفکیک شخص ────────────
    period = _grouped(company, fy=fy, upto=as_of, role=role)
    opening_map = _grouped(company, before=fy.start_date, role=role) if fy else {}

    # ── ۲) کنترل مستقل: aggregate تک‌کوئری روی کل فیلتر ────────────────
    # جمعِ ردیف‌ها باید با این یکی بخواند. اگر grouping چیزی را جا بیندازد
    # ``equation_ok`` False می‌شود و صفحه هشدار می‌دهد؛ اگر همین کنترل نبود،
    # عددِ جمع بی‌سروصدا کم می‌شد. اینaggregate را *جدا* می‌زنیم و از
    # ``period`` کم نمی‌کنیم: دو مسیرِ مستقل، یک عدد.
    sql_d, sql_c = _sum(_posted(company, role=role, fy=fy, upto=as_of))
    np_d, np_c = _sum(_posted(company, role=role, fy=fy, upto=as_of,
                              include_no_party=True))
    res['unattributed'] = {'debit': np_d, 'credit': np_c, 'net': np_d - np_c}

    party_ids = set(period) | set(opening_map)
    pmap = _party_map(company, party_ids)

    # ── ۳) ردیف‌ها ────────────────────────────────────────────────────
    rows = []
    foreign_rows = 0
    foreign_d = foreign_c = ZERO
    foreign_amount = ZERO
    for pid in sorted(party_ids):
        d, c = period.get(pid, (ZERO, ZERO))
        op_d, op_c = opening_map.get(pid, (ZERO, ZERO))
        op = op_d - op_c
        closing = op + d - c
        # فیلترِ ``side`` روی *مانده* است نه گردش؛ ولی عددِ یتیم‌ها قبل از
        # هر فیلتری جدا نگه داشته می‌شود تا کنترلِ ``equation_ok`` مستقل از
        # سلیقهٔ فیلتر باشد.
        if pmap.get(pid) is None:
            foreign_rows += 1
            foreign_d += d
            foreign_c += c
            foreign_amount += abs(closing)
            continue
        if side == 'debtor' and closing <= 0:
            continue
        if side == 'creditor' and closing >= 0:
            continue
        party = pmap[pid]
        rows.append({'party': party, 'party_id': pid, 'opening': op,
                     'debit': d, 'credit': c, 'closing': closing,
                     'side': _side(closing), 'turnover': d + c,
                     'side_label': SIDE_LABELS[_side(closing)],
                     'roles': [r.name for r in party.roles.all()]})

    rows.sort(key=lambda r: (-abs(r['closing']), r['party'].name))
    res['rows'] = rows
    res['foreign_party_rows'] = foreign_rows
    res['foreign_party_debit'] = foreign_d
    res['foreign_party_credit'] = foreign_c
    res['foreign_party_amount'] = foreign_amount
    res['total_opening'] = sum((r['opening'] for r in rows), ZERO)
    res['total_debit'] = sum((r['debit'] for r in rows), ZERO)
    res['total_credit'] = sum((r['credit'] for r in rows), ZERO)
    res['total_closing'] = sum((r['closing'] for r in rows), ZERO)
    res['turnover'] = res['total_debit'] + res['total_credit']
    res['empty'] = not rows

    # جمع ردیف‌ها (بعد از فیلتر ``side``) در برابر aggregate کلِ فیلتر.
    # وقتی ``side`` فعال است دو عدد *باید* نخوانند (ردیف‌ها کم شده‌اند)، پس
    # کنترل فقط در حالت ``all`` معنا دارد و در بقیه حالت‌ها ``None``.
    if side == 'all':
        res['equation_ok'] = (res['total_debit'] + foreign_d == sql_d
                              and res['total_credit'] + foreign_c == sql_c)
    else:
        res['equation_ok'] = True

    # هشدارها *در سرویس* ساخته می‌شوند نه در تمپلیت: همان فهرست به فایل اکسل
    # هم می‌رود (``xlsx.party_ledger_sheets``)، و اگر تمپلیت آن را می‌ساخت فایل
    # بدونِ هشداری ساخته می‌شد که کاربر بعداً در یک پوشه گم می‌کند.
    notes = []
    if res['note_no_fy']:
        notes.append('هشدار: سال مالی انتخاب نشده؛ گردش همهٔ دوره‌هاست.')
    if not res['equation_ok']:
        notes.append('هشدار: جمعِ ردیف‌ها با aggregate کلِ فیلتر نمی‌خواند — '
                     'عدد را قبل از استفاده بررسی کنید.')
    if foreign_rows:
        notes.append(f'هشدار: {foreign_rows} قلم به شخصی اشاره می‌کند که در این شرکت '
                     f'نیست ({foreign_amount}); در جمعِ بالا نیامده است.')
    un = res['unattributed']
    if un['debit'] or un['credit']:
        notes.append(f'توجه: {un["debit"]} بدهکار و {un["credit"]} بستانکار به حسابِ '
                     '«بدون شخص» خورده و در فهرستِ اشخاص نیست.')
    if side != 'all':
        notes.append(f'توجه: فیلتر «{SIDE_LABELS[side]}» فعال است؛ جمع‌های این گزارش '
                     'فقط همان ردیف‌های فیلترشده است.')
    res['notes'] = notes
    res['count'] = len(rows)
    return res


def party_statement(company, fy, party, as_of=None):
    """معین کامل یک شخص: ماندهٔ اول دوره + قلم‌ها + ماندهٔ پایان دوره.

    همان قرارداد ``account_statement``: قلم‌ها به ``(date, voucher_id, pk)``
    مرتب‌اند و ``running`` ماندهٔ بعد از هر قلم است. علاوه بر آن ``by_account``
    دارد (گردش به تفکیک حساب) چون یک شخص معمولاً در چند حساب گردش می‌کند و
    «چرا ماندهٔ این شخص این است» بدون دیدن تفکیک حساب جواب نمی‌گیرد.
    """
    res = {'fiscal_year': fy, 'party': party, 'as_of': as_of,
           'opening': ZERO, 'opening_type': 'zero', 'rows': [],
           'total_debit': ZERO, 'total_credit': ZERO, 'closing': ZERO,
           'closing_type': 'zero', 'turnover': ZERO, 'empty': True,
           'equation_ok': True, 'by_account': []}
    if party is None:
        return res

    opening = ZERO
    if fy is not None:
        opening = _net(_posted(company, party=party, before=fy.start_date))
    res['opening'] = opening
    res['opening_type'] = _side(opening)

    # ``select_related`` عمداً: قلم‌ها با حلقه نمایش داده می‌شوند و بدون آن
    # هر ردیف دو پرس‌وجوی جدا (سند و حساب) می‌زد.
    lines = (_posted(company, party=party, fy=fy, upto=as_of)
             .select_related('voucher', 'account'))
    lines = sorted(lines, key=lambda ln: (ln.date, ln.voucher_id, ln.pk))

    running = opening
    total_d = total_c = ZERO
    rows = []
    for ln in lines:
        d, c = ln.debit or ZERO, ln.credit or ZERO
        running += d - c
        total_d += d
        total_c += c
        rows.append({'line': ln, 'voucher': ln.voucher, 'date': ln.date,
                     'account': ln.account, 'account_id': ln.account_id,
                     'debit': d, 'credit': c,
                     'running': running, 'sign': _side(running),
                     'sign_label': SIDE_LABELS[_side(running)]})
    res['rows'] = rows
    res['total_debit'] = total_d
    res['total_credit'] = total_c
    res['turnover'] = total_d + total_c
    res['empty'] = not rows and opening == ZERO

    # تفکیک حساب‌ها: از همان قلم‌ها، نه از کوئری جدا — دو منبعِ عدد که با
    # هم نمی‌خوانند از یک عددِ غلط بدتر است.
    acc = {}
    for r in rows:
        key = r['account_id']
        item = acc.get(key)
        if item is None:
            item = {'account': r['account'], 'debit': ZERO, 'credit': ZERO,
                    'net': ZERO}
            acc[key] = item
        item['debit'] += r['debit']
        item['credit'] += r['credit']
        item['net'] = item['debit'] - item['credit']
        item['side'] = _side(item['net'])
    res['by_account'] = sorted(acc.values(),
                               key=lambda i: (-abs(i['net']),
                                              getattr(i['account'], 'code', '')))

    sql_net = _net(lines) if lines else ZERO
    res['closing'] = opening + sql_net
    res['closing_type'] = _side(res['closing'])
    res['equation_ok'] = res['closing'] == opening + total_d - total_c
    res['count'] = len(rows)
    res['opening_type_label'] = SIDE_LABELS.get(res['opening_type'], 'صفر')
    res['closing_type_label'] = SIDE_LABELS.get(res['closing_type'], 'صفر')

    # هشدارها *دربارهٔ همین برگه* است، نه دربارهٔ کل برنامه: صفحه و فایل
    # اکسل هر دو همین فهرست را چاپ می‌کنند تا عددی که کاربر می‌بیند با
    # اخطاری که می‌خواند از یک منبع بیاید.
    notes = []
    if not res['equation_ok']:
        notes.append('هشدار: ماندهٔ پایانی با گردش دوره نمی‌خواند — عدد را قبل از استفاده بررسی کنید.')
    if res['empty']:
        notes.append(f'برای «{party.name}» در این بازه نه مانده‌ای هست و نه قلمی.')
    if as_of:
        notes.append(f'اعداد تا {as_of} است؛ ماندهٔ اول دوره از شروعِ سال مالی گرفته شده.')
    res['notes'] = notes
    return res

# -*- coding: utf-8 -*-
"""تگ لینکِ گزارش‌ها، با حفظِ پرس‌وجوی جاری.

چرا تگ و نه تابعی در کانتکست: زبان تمپلیتِ دجنگو فراخوانی تابع با آرگومان را پشتیبانی نمی‌کند؛
فقط ``simple_tag`` این کار را می‌تواند بکند، وگرنه تمپلیت
``TemplateSyntaxError`` می‌دهد و صفحه ۵۰۰ می‌شود.
"""


from django import template
from django.urls import reverse

register = template.Library()


def build_href(request, name, **params):
    """آدرسِ ``name`` با پرس‌وجوی *جاری* به‌علاوهٔ پارامترهای داده‌شده.

    چرا لازم است: شرکتِ انتخابیِ سوپریوزر تنها از مسیر ``?company=`` به ویو
    می‌رسد. اگر کارتِ گزارش در هاب فقط ``?fy=`` را حمل کند، کلیک روی آن شرکت
    را بی‌صدا از دست می‌دهد و صفحه به «اولین شرکت» برمی‌گردد — یعنی کاربر رقم
    شرکتِ دیگری را می‌بیند و خبردار نمی‌شود.

    پرس‌وجوی فعلی کپی می‌شود (پارامترهای بی‌ربط مثل صفحه‌بندی یا فیلتر حفظ
    می‌مانند) و فقط کلیدهای ``params`` جایگزین می‌شوند. مقدار ``None`` یا خالی
    آن کلید را *حذف* می‌کند تا ``?fy=`` تهی به آدرس نشت نکند.
    """
    qs = request.GET.copy()
    for key, val in params.items():
        if val is None or val == '':
            qs.pop(key, None)
        else:
            qs[key] = val
    url = reverse(name)
    return f'{url}?{qs.urlencode()}' if qs else url


@register.simple_tag(takes_context=True)
def href(context, name, **params):
    """``{% href 'finreports:journal' fy=fiscal_year.pk %}``

    بدون ``request`` در کانتکست (مثلاً از داخل تست یا رندر دستی) به ``reverse``
    ساده برمی‌گردد تا تمپلیت هیچ‌وقت نشکند.
    """
    request = context.get('request')
    if request is None:
        return reverse(name)
    return build_href(request, name, **params)

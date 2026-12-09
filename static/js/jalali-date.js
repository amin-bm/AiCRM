/* AiCRM — Jalali (Shamsi) date picker.
 *
 * Self-contained: no external library, no network. The Jalali <-> Gregorian
 * conversion is a direct port of FarsiWeb's jalali.c — the very algorithm
 * jdatetime/jalali_core uses on the server — so the calendar, the text in the
 * input and the date stored in the database can never drift apart.
 *
 * Markup produced by core.jalali.JalaliDateInput:
 *
 *   <span class="jdp" data-jdp>
 *     <input class="input jdp-input" ...>
 *     <button class="jdp-toggle">…</button>
 *   </span>
 */
(function () {
  'use strict';

  var FA = '۰۱۲۳۴۵۶۷۸۹';
  var AR = '٠١٢٣٤٥٦٧٨٩';

  var MONTHS = [
    'فروردین', 'اردیبهشت', 'خرداد', 'تیر', 'مرداد', 'شهریور',
    'مهر', 'آبان', 'آذر', 'دی', 'بهمن', 'اسفند',
  ];
  var WEEKDAYS = ['شنبه', 'یک‌شنبه', 'دوشنبه', 'سه‌شنبه', 'چهارشنبه', 'پنج‌شنبه', 'جمعه'];
  var WEEKDAYS_SHORT = ['ش', 'ی', 'د', 'س', 'چ', 'پ', 'ج'];

  /* ------------------------------------------------------------------ *
   *  Conversion (port of FarsiWeb jalali.c)
   * ------------------------------------------------------------------ */

  var G_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  var J_DAYS = [31, 31, 31, 31, 31, 31, 30, 30, 30, 30, 30, 29];

  function div(a, b) {
    return Math.floor(a / b);
  }

  function gregorianToJalali(gyear, gmonth, gday) {
    var gy = gyear - 1600;
    var gm = gmonth - 1;
    var dayNo =
      365 * gy + div(gy + 3, 4) - div(gy + 99, 100) + div(gy + 399, 400) + gday - 1 - 79;

    for (var i = 0; i < gm; i += 1) dayNo += G_DAYS[i];
    if (gm > 1 && ((gy % 4 === 0 && gy % 100 !== 0) || gy % 400 === 0)) dayNo += 1;

    var np = div(dayNo, 12053);
    dayNo %= 12053;
    var jy = 979 + 33 * np + 4 * div(dayNo, 1461);
    dayNo %= 1461;

    if (dayNo >= 366) {
      dayNo -= 1;
      jy += div(dayNo, 365);
      dayNo %= 365;
    }

    var mi = 0;
    for (; mi < 11; mi += 1) {
      if (dayNo < J_DAYS[mi]) break;
      dayNo -= J_DAYS[mi];
    }

    return { jy: jy, jm: mi < 11 ? mi + 1 : 12, jd: dayNo + 1 };
  }

  function jalaliToGregorian(jyear, jmonth, jday) {
    var jy = jyear - 979;
    var dayNo =
      365 * jy + div(jy, 33) * 8 + div((jy % 33) + 3, 4) + jday - 1 + 79;

    for (var i = 0; i < jmonth - 1; i += 1) dayNo += J_DAYS[i];

    var gy = 1600 + 400 * div(dayNo, 146097);
    dayNo %= 146097;
    var leap = 1;

    if (dayNo >= 36525) {
      dayNo -= 1;
      gy += 100 * div(dayNo, 36524);
      dayNo %= 36524;
      if (dayNo >= 365) dayNo += 1;
      else leap = 0;
    }

    gy += 4 * div(dayNo, 1461);
    dayNo %= 1461;

    if (dayNo >= 366) {
      leap = 0;
      dayNo -= 1;
      gy += div(dayNo, 365);
      dayNo %= 365;
    }

    var mi = 0;
    while (dayNo >= G_DAYS[mi] + (mi === 1 ? leap : 0)) {
      dayNo -= G_DAYS[mi] + (mi === 1 ? leap : 0);
      mi += 1;
    }

    return new Date(Date.UTC(gy, mi, dayNo + 1));
  }

  /** Length of a Jalali month (Esfand is 29 or 30 depending on the year). */
  function jalaliMonthLength(jy, jm) {
    if (jm <= 6) return 31;
    if (jm <= 11) return 30;
    // Esfand: days between 1 Esfand and 1 Farvardin of the next year.
    var a = jalaliToGregorian(jy, 12, 1).getTime();
    var b = jalaliToGregorian(jy + 1, 1, 1).getTime();
    return Math.round((b - a) / 86400000);
  }

  /** Index of the weekday a Jalali month starts on, Persian week (شنبه = 0). */
  function jalaliFirstWeekday(jy, jm) {
    return (jalaliToGregorian(jy, jm, 1).getUTCDay() + 1) % 7;
  }

  function todayJalali() {
    var now = new Date();
    return gregorianToJalali(now.getFullYear(), now.getMonth() + 1, now.getDate());
  }

  /* ------------------------------------------------------------------ *
   *  Text helpers
   * ------------------------------------------------------------------ */

  function toFa(text) {
    return String(text).replace(/[0-9]/g, function (d) {
      return FA[Number(d)];
    });
  }

  function toLatin(text) {
    return String(text)
      .replace(/[۰-۹]/g, function (d) {
        return String(FA.indexOf(d));
      })
      .replace(/[٠-٩]/g, function (d) {
        return String(AR.indexOf(d));
      });
  }

  var RE = /^(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})$/;

  /** Parse «۱۴۰۵/۰۹/۱۷» (or latin/`-`/`.` variants) → {jy,jm,jd} or null. */
  function parseJalali(text) {
    if (!text) return null;
    var m = toLatin(String(text).trim()).match(RE);
    if (!m) return null;
    var jy = Number(m[1]);
    var jm = Number(m[2]);
    var jd = Number(m[3]);
    if (jm < 1 || jm > 12) return null;
    if (jd < 1 || jd > jalaliMonthLength(jy, jm)) return null;
    return { jy: jy, jm: jm, jd: jd };
  }

  function formatJalali(jy, jm, jd) {
    return toFa(
      String(jy).padStart(4, '0') +
        '/' + String(jm).padStart(2, '0') +
        '/' + String(jd).padStart(2, '0'),
    );
  }

  /* ------------------------------------------------------------------ *
   *  Popup
   * ------------------------------------------------------------------ */

  var popEl = null;
  var openInput = null;
  var view = null; // { jy, jm } currently displayed month

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function build() {
    popEl = el('div', 'jdp-pop');
    popEl.hidden = true;
    popEl.setAttribute('role', 'dialog');
    popEl.setAttribute('aria-label', 'تقویم شمسی');

    var head = el('div', 'jdp-head');

    function navBtn(action, glyph, label) {
      var b = el('button', 'jdp-nav', glyph);
      b.type = 'button';
      b.dataset.jdpNav = action;
      b.title = label;
      b.setAttribute('aria-label', label);
      return b;
    }

    head.appendChild(navBtn('prev-year', '»', 'سال قبل'));
    head.appendChild(navBtn('prev-month', '›', 'ماه قبل'));

    var title = el('div', 'jdp-title');
    title.setAttribute('aria-live', 'polite');
    head.appendChild(title);

    head.appendChild(navBtn('next-month', '‹', 'ماه بعد'));
    head.appendChild(navBtn('next-year', '«', 'سال بعد'));
    popEl.appendChild(head);

    var week = el('div', 'jdp-grid jdp-week');
    WEEKDAYS_SHORT.forEach(function (w, i) {
      week.appendChild(el('span', 'jdp-weekday' + (i === 6 ? ' jdp-weekend' : ''), w));
    });
    popEl.appendChild(week);

    var days = el('div', 'jdp-grid jdp-days');
    popEl.appendChild(days);

    var foot = el('div', 'jdp-foot');
    var todayBtn = el('button', 'jdp-foot-btn', 'امروز');
    todayBtn.type = 'button';
    todayBtn.dataset.jdpAction = 'today';
    var clearBtn = el('button', 'jdp-foot-btn jdp-clear', 'پاک کردن');
    clearBtn.type = 'button';
    clearBtn.dataset.jdpAction = 'clear';
    foot.appendChild(todayBtn);
    foot.appendChild(clearBtn);
    popEl.appendChild(foot);

    popEl.addEventListener('click', function (e) {
      var nav = e.target.closest('[data-jdp-nav]');
      if (nav) {
        move(nav.dataset.jdpNav);
        return;
      }
      var action = e.target.closest('[data-jdp-action]');
      if (action) {
        if (action.dataset.jdpAction === 'today') {
          var t = todayJalali();
          setValue(t.jy, t.jm, t.jd);
          view = { jy: t.jy, jm: t.jm };
          render();
        } else {
          setValue(null);
          close();
        }
        return;
      }
      var day = e.target.closest('[data-jdp-day]');
      if (day) setValue(view.jy, view.jm, Number(day.dataset.jdpDay));
    });

    document.body.appendChild(popEl);
    popEl._title = title;
    popEl._days = days;
  }

  function move(action) {
    if (action === 'prev-month') {
      view.jm -= 1;
      if (view.jm < 1) {
        view.jm = 12;
        view.jy -= 1;
      }
    } else if (action === 'next-month') {
      view.jm += 1;
      if (view.jm > 12) {
        view.jm = 1;
        view.jy += 1;
      }
    } else if (action === 'prev-year') {
      view.jy -= 1;
    } else if (action === 'next-year') {
      view.jy += 1;
    }
    render();
  }

  function render() {
    var jy = view.jy;
    var jm = view.jm;
    popEl._title.textContent = MONTHS[jm - 1] + ' ' + toFa(jy);

    var days = popEl._days;
    days.textContent = '';

    var selected = parseJalali(openInput && openInput.value);
    var today = todayJalali();
    var isTodayMonth = today.jy === jy && today.jm === jm;

    var offset = jalaliFirstWeekday(jy, jm);
    for (var i = 0; i < offset; i += 1) days.appendChild(el('span', 'jdp-blank'));

    var total = jalaliMonthLength(jy, jm);
    for (var d = 1; d <= total; d += 1) {
      var cls = 'jdp-day';
      if (isTodayMonth && d === today.jd) cls += ' jdp-today';
      if (selected && selected.jy === jy && selected.jm === jm && selected.jd === d) {
        cls += ' jdp-selected';
      }
      var b = el('button', cls, toFa(d));
      b.type = 'button';
      b.dataset.jdpDay = String(d);
      b.setAttribute('aria-label', MONTHS[jm - 1] + ' ' + toFa(d) + ' ' + toFa(jy));
      days.appendChild(b);
    }
  }

  function place() {
    if (!popEl || !openInput) return;
    var r = openInput.getBoundingClientRect();
    var w = popEl.offsetWidth;
    var h = popEl.offsetHeight;
    var vw = window.innerWidth;
    var vh = window.innerHeight;

    var left = r.right - w; // RTL: align with the field's right edge
    if (left < 8) left = 8;
    if (left + w > vw - 8) left = Math.max(8, vw - w - 8);

    var top = r.bottom + 6;
    if (top + h > vh - 8) {
      var above = r.top - h - 6;
      top = above > 8 ? above : Math.max(8, vh - h - 8);
    }
    popEl.style.left = Math.round(left) + 'px';
    popEl.style.top = Math.round(top) + 'px';
  }

  function isOpenFor(input) {
    return Boolean(popEl) && !popEl.hidden && openInput === input;
  }

  function openFor(wrap) {
    var input = wrap.querySelector('input');
    if (!input || isOpenFor(input)) return;
    if (!popEl) build();

    openInput = input;
    var parsed = parseJalali(input.value);
    var now = todayJalali();
    view = parsed ? { jy: parsed.jy, jm: parsed.jm } : { jy: now.jy, jm: now.jm };

    render();
    popEl.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    place();
  }

  function close() {
    if (!popEl) return;
    popEl.hidden = true;
    if (openInput) openInput.setAttribute('aria-expanded', 'false');
    openInput = null;
  }

  function setValue(jy, jm, jd) {
    if (!openInput) return;
    openInput.value = jy ? formatJalali(jy, jm, jd) : '';
    openInput.classList.remove('jdp-invalid');
    openInput.dispatchEvent(new Event('input', { bubbles: true }));
    openInput.dispatchEvent(new Event('change', { bubbles: true }));
    close();
  }

  var api = {
    gregorianToJalali: gregorianToJalali,
    jalaliToGregorian: jalaliToGregorian,
    jalaliMonthLength: jalaliMonthLength,
    parseJalali: parseJalali,
    formatJalali: formatJalali,
    toFa: toFa,
  };

  /* Headless (conversion tests under node): expose the maths, skip the DOM. */
  if (typeof document === 'undefined' || typeof window === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    return;
  }

  /* ------------------------------------------------------------------ *
   *  Wiring (delegated, so forms injected into modals work too)
   * ------------------------------------------------------------------ */

  document.addEventListener('click', function (e) {
    if (popEl && popEl.contains(e.target)) return;

    var wrap = e.target.closest('[data-jdp]');
    if (wrap) {
      if (e.target.closest('.jdp-toggle')) {
        e.preventDefault();
        if (isOpenFor(wrap.querySelector('input'))) close();
        else openFor(wrap);
      } else {
        openFor(wrap); // clicking the field itself only opens, never toggles shut
      }
      return;
    }
    close();
  });

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') close();
  });

  function refresh() {
    if (!popEl || popEl.hidden) return;
    if (!openInput || !document.body.contains(openInput)) {
      close(); // e.g. its modal was torn down
      return;
    }
    place();
  }

  window.addEventListener('resize', refresh);
  window.addEventListener('scroll', refresh, true);

  /* Normalise whatever the user typed on blur: «1405-9-7» → «۱۴۰۵/۰۹/۰۷».
     Invalid text is only flagged, never rewritten — the server stays the
     final authority and renders its own error. */
  document.addEventListener(
    'focusout',
    function (e) {
      var input = e.target;
      if (!input.classList || !input.classList.contains('jdp-input')) return;
      var value = input.value.trim();
      if (!value) {
        input.classList.remove('jdp-invalid');
        return;
      }
      var parsed = parseJalali(value);
      if (parsed) {
        input.value = formatJalali(parsed.jy, parsed.jm, parsed.jd);
        input.classList.remove('jdp-invalid');
      } else {
        input.classList.add('jdp-invalid');
      }
    },
    true,
  );

  /* Exposed for reuse / debugging. */
  window.JalaliDate = api;
})();

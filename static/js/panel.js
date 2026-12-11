/* AiCRM — پنل مدیریت: منوی موبایل، مودال، drag&drop بورد */
(function () {
  'use strict';

  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';

  /* ---------- سایدبار موبایل (کشویی + backdrop + قفل اسکرول) ---------- */
  var burger = document.getElementById('pl-burger');
  var backdrop = document.getElementById('pl-backdrop');
  var sideClose = document.getElementById('pl-side-close');
  var side = document.getElementById('pl-side');

  function isMobile() { return window.matchMedia('(max-width: 1000px)').matches; }

  function openSide() {
    document.body.classList.add('side-open');
    if (backdrop) backdrop.classList.add('is-show');
    if (burger) burger.setAttribute('aria-expanded', 'true');
  }

  function closeSide() {
    document.body.classList.remove('side-open');
    if (backdrop) backdrop.classList.remove('is-show');
    if (burger) burger.setAttribute('aria-expanded', 'false');
  }

  function toggleSide() {
    if (document.body.classList.contains('side-open')) closeSide();
    else openSide();
  }

  if (burger) burger.addEventListener('click', toggleSide);
  if (sideClose) sideClose.addEventListener('click', closeSide);
  if (backdrop) backdrop.addEventListener('click', closeSide);

  /* بستن منو بعد از زدن روی هر لینک (در موبایل) */
  if (side) {
    side.addEventListener('click', function (event) {
      if (isMobile() && event.target.closest('.pl-link')) closeSide();
    });
  }

  /* با بزرگ‌شدن پنجره، منوی کشویی بسته شود */
  window.addEventListener('resize', function () {
    if (!isMobile()) closeSide();
  });

  /* ---------- مودال ---------- */
  var overlay = document.getElementById('pl-overlay');
  var modalTitle = document.getElementById('pl-modal-title');
  var modalBody = document.getElementById('pl-modal-body');

  function closeModal() {
    if (!overlay) return;
    overlay.hidden = true;
    if (modalBody) modalBody.innerHTML = '';
  }

  document.addEventListener('click', function (event) {
    var trigger = event.target.closest('[data-modal-open]');
    if (trigger) {
      if (modalTitle) modalTitle.textContent = trigger.getAttribute('data-modal-title') || '';
      var targetSelector = trigger.getAttribute('data-modal-target');
      var source = targetSelector ? document.querySelector(targetSelector) : null;
      if (modalBody) {
        modalBody.innerHTML = source ? source.innerHTML : (trigger.getAttribute('data-modal-html') || '');
      }
      if (overlay) overlay.hidden = false;
      var focusable = modalBody && modalBody.querySelector('input, select, textarea, button');
      if (focusable) focusable.focus();
      return;
    }
    if (event.target.id === 'pl-modal-close' || event.target === overlay) closeModal();
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') { closeModal(); closeSide(); }
  });

  /* ---------- کپی کد عضویت ---------- */
  document.addEventListener('click', function (event) {
    var copy = event.target.closest('[data-copy]');
    if (!copy) return;
    var text = copy.getAttribute('data-copy');
    if (navigator.clipboard) navigator.clipboard.writeText(text);
    var old = copy.textContent;
    copy.textContent = 'کپی شد ✓';
    setTimeout(function () { copy.textContent = old; }, 1400);
  });

  /* ---------- تأیید قبل از حذف/تغییر ---------- */
  document.addEventListener('submit', function (event) {
    var form = event.target;
    var message = form.getAttribute('data-confirm');
    if (message && !window.confirm(message)) event.preventDefault();
  });

  /* ---------- drag & drop روی بورد کارتابل‌ها ---------- */
  var board = document.querySelector('.pl-board');
  if (!board) return;

  var dragging = null;

  board.addEventListener('dragstart', function (event) {
    var card = event.target.closest('.kb-card');
    if (!card) return;
    dragging = card;
    card.classList.add('is-dragging');
    event.dataTransfer.effectAllowed = 'move';
    try { event.dataTransfer.setData('text/plain', card.getAttribute('data-deal-id')); } catch (e) {}
  });

  board.addEventListener('dragend', function () {
    if (dragging) dragging.classList.remove('is-dragging');
    dragging = null;
    board.querySelectorAll('.kb-col.is-over').forEach(function (col) { col.classList.remove('is-over'); });
  });

  board.addEventListener('dragover', function (event) {
    var col = event.target.closest('.kb-col');
    if (!col || !dragging) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    board.querySelectorAll('.kb-col.is-over').forEach(function (item) {
      if (item !== col) item.classList.remove('is-over');
    });
    col.classList.add('is-over');
  });

  board.addEventListener('dragleave', function (event) {
    var col = event.target.closest('.kb-col');
    if (col && !col.contains(event.relatedTarget)) col.classList.remove('is-over');
  });

  board.addEventListener('drop', function (event) {
    var col = event.target.closest('.kb-col');
    if (!col || !dragging) return;
    event.preventDefault();
    col.classList.remove('is-over');

    var dealId = dragging.getAttribute('data-deal-id');
    var stage = col.getAttribute('data-stage');
    var url = '/panel/deals/' + dealId + '/move/';

    var body = new URLSearchParams();
    body.set('csrfmiddlewaretoken', csrf);
    body.set('stage', stage);
    body.set('next', window.location.pathname + window.location.search);

    dragging.style.opacity = '.4';
    fetch(url, {
      method: 'POST',
      headers: { 'X-CSRFToken': csrf, 'X-Requested-With': 'fetch' },
      body: body.toString(),
    }).then(function (response) {
      window.location.reload();
    }).catch(function () {
      dragging.style.opacity = '';
      window.alert('ثبت تغییر جایگاه ناموفق بود. صفحه را تازه‌سازی کنید.');
    });
  });
}());


/* --- سوییچ شرکت: بستن منو با کلیک بیرون یا کلید Esc --- */
(function () {
  document.addEventListener('click', function (e) {
    var open = document.querySelector('details.csw-details[open]');
    if (open && !open.contains(e.target)) open.removeAttribute('open');
  });
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') {
      document.querySelectorAll('details.csw-details[open]').forEach(function (d) {
        d.removeAttribute('open');
      });
    }
  });
})();

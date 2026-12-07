/* AiCRM — shared UI behaviors: modal, toasts, delete confirm, task toggle, user menu */
window.AiCRM = (function () {
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const csrf = csrfMeta ? csrfMeta.content : '';
  const overlay = document.getElementById('modal-overlay');
  const modalTitle = document.getElementById('modal-title');
  const modalBody = document.getElementById('modal-body');
  const toastStack = document.getElementById('toast-stack');

  /* ---------- Toasts ---------- */

  function toast(message, level) {
    if (!toastStack) return;
    const el = document.createElement('div');
    el.className = 'toast' + (level === 'error' || level === 'warning' ? ' toast-error' : '');
    el.textContent = message;
    toastStack.appendChild(el);
    requestAnimationFrame(() => el.classList.add('show'));
    setTimeout(() => {
      el.classList.remove('show');
      setTimeout(() => el.remove(), 300);
    }, 3500);
  }

  /* ---------- Modal ---------- */

  function openModal(title, html) {
    if (!overlay) return;
    modalTitle.textContent = title;
    modalBody.innerHTML = html;
    overlay.hidden = false;
    document.body.classList.add('modal-open');
    const first = modalBody.querySelector('input, select, textarea');
    if (first) setTimeout(() => first.focus(), 60);
  }

  function closeModal() {
    if (!overlay) return;
    overlay.hidden = true;
    modalBody.innerHTML = '';
    document.body.classList.remove('modal-open');
  }

  /* Open a pre-rendered form (kept in a hidden .form-store block) in the modal. */
  function openForm(formId, title) {
    const source = document.getElementById(formId);
    if (!source) return;
    openModal(title, source.innerHTML);
  }

  /* Delete confirmation built with safe DOM APIs (label inserted as text). */
  function confirmDelete(url, label) {
    if (!overlay) return;
    modalTitle.textContent = 'تأیید حذف';
    modalBody.innerHTML = '';

    const p = document.createElement('p');
    p.className = 'confirm-text';
    p.textContent = 'آیا از حذف «' + label + '» مطمئن هستید؟ این عمل قابل بازگشت نیست.';

    const form = document.createElement('form');
    form.method = 'post';
    form.action = url;
    form.innerHTML =
      '<input type="hidden" name="csrfmiddlewaretoken" value="' + csrf + '">' +
      '<div class="form-actions">' +
      '<button type="button" class="btn btn-ghost" data-modal-close>انصراف</button>' +
      '<button type="submit" class="btn btn-danger">بله، حذف کن</button>' +
      '</div>';

    modalBody.append(p, form);
    overlay.hidden = false;
    document.body.classList.add('modal-open');
  }

  /* ---------- Global event wiring ---------- */

  if (overlay) {
    document.getElementById('modal-close').addEventListener('click', closeModal);
    overlay.addEventListener('click', (e) => {
      if (e.target === overlay) closeModal();
    });
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && overlay && !overlay.hidden) closeModal();
  });

  document.addEventListener('click', (e) => {
    if (e.target.closest('[data-modal-close]')) closeModal();
  });

  /* Task toggle (delegated, works on dashboard + tasks page) */
  document.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-toggle-url]');
    if (!btn) return;
    fetch(btn.dataset.toggleUrl, {
      method: 'POST',
      headers: { 'X-CSRFToken': csrf },
    })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((data) => {
        const row = btn.closest('.task-row');
        if (row) row.classList.toggle('done', data.done);
      })
      .catch(() => location.reload());
  });

  /* User dropdown */
  const userBtn = document.getElementById('user-menu-btn');
  const userDropdown = document.getElementById('user-dropdown');
  if (userBtn && userDropdown) {
    userBtn.addEventListener('click', (e) => {
      e.stopPropagation();
      userDropdown.hidden = !userDropdown.hidden;
    });
    document.addEventListener('click', (e) => {
      if (!userDropdown.hidden && !userDropdown.contains(e.target)) userDropdown.hidden = true;
    });
  }

  /* Surface Django messages as toasts */
  document.querySelectorAll('#django-messages .server-msg').forEach((el) => {
    toast(el.textContent.trim(), el.dataset.level);
  });

  return { openForm, confirmDelete, closeModal, toast };
})();

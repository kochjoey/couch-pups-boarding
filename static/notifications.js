(() => {
  const bell = document.getElementById('notice-bell');
  const panel = document.getElementById('notification-panel');
  const list = panel.querySelector('.notice-list');
  const more = panel.querySelector('[data-more-notices]');
  let loadingMore = false;
  const badge = bell.querySelector('span');
  const error = document.getElementById('notice-error');
  const schedule = document.getElementById('schedule-confirmations');
  const phone = matchMedia('(max-width:1000px)');
  const actions = bell.parentElement;
  const menu = document.getElementById('menu');
  let errorTimer, readTimer;
  let requests = Promise.resolve();
  const pending = new Set();
  const observer = new IntersectionObserver(entries => {
    if (panel.hidden || document.hidden) return;
    for (const {target, intersectionRatio} of entries) {
      if (intersectionRatio < 0.5 || !list.contains(target)) continue;
      observer.unobserve(target);
      if (target.dataset.state === 'unread') pending.add(target.dataset.key);
    }
    if (pending.size && !readTimer) readTimer = setTimeout(sendReads, 120);
  }, {root:list, threshold:0.5});

  function sendReads() {
    clearTimeout(readTimer);
    readTimer = null;
    if (!pending.size) return;
    refresh('read', [...pending]);
    pending.clear();
  }
  function watchRows() {
    observer.disconnect();
    if (panel.hidden || document.hidden) return;
    for (const row of list.children) {
      if (row.dataset.state === 'unread') observer.observe(row);
    }
  }

  function position() {
    if (panel.hidden) return;
    const box = bell.getBoundingClientRect();
    const top = box.bottom + 10;
    panel.style.top = top + 'px';
    panel.style.right = Math.max(12, Math.min(innerWidth - box.right, innerWidth - panel.offsetWidth - 12)) + 'px';
    panel.style.maxHeight = Math.min(570, innerHeight - top - 12) + 'px';
  }
  function placeBell() {
    if (phone.matches) menu.before(bell);
    else actions.prepend(bell);
    position();
  }
  function close(focus = false) {
    observer.disconnect();
    sendReads();
    panel.hidden = true;
    bell.setAttribute('aria-expanded', 'false');
    if (focus) bell.focus();
  }
  function syncList() {
    const empty = !list.childElementCount;
    panel.querySelector('.notice-empty').hidden = !empty;
    panel.querySelector('[data-action="delete-all"]').hidden = empty;
    more.hidden = true;
    watchRows();
  }
  function nextBatch() {
    if (panel.hidden || loadingMore || list.childElementCount >= Number(list.dataset.total)) return;
    loadingMore = true;
    list.setAttribute('aria-busy', 'true');
    refresh(null, [], true);
  }
  function checkScroll() {
    if (list.scrollHeight - list.scrollTop - list.clientHeight < 160) nextBatch();
  }
  list.addEventListener('scroll', checkScroll, {passive:true});
  more.addEventListener('click', nextBatch);
  let lastPanel, lastSchedule;
  function update(data) {
    const focused = document.activeElement;
    const key = focused.closest('[data-key]')?.dataset.key;
    const previous = list.scrollTop;
    badge.hidden = !data.unread;
    badge.textContent = data.unread > 99 ? '99+' : data.unread;
    bell.setAttribute('aria-label', data.unread ? 'Notifications, ' + data.unread + ' unread' : 'Notifications');
    if (data.read) {
      const seen = new Set(data.read);
      for (const row of document.querySelectorAll('.notice-item, .carryover')) {
        if (seen.has(row.dataset.key)) row.dataset.state = 'read';
      }
      lastPanel = lastSchedule = null;
      return;
    }
    const changed = list.dataset.snapshot !== data.snapshot;
    list.dataset.total = data.total;
    list.dataset.snapshot = data.snapshot;
    if (data.offset) {
      list.insertAdjacentHTML('beforeend', data.panel);
      lastPanel = null;
    } else if (data.removed && list.childElementCount > data.page_size) {
      // Deleting a row on a later page must not jump back to the beginning.
      [...list.children].find(row => row.dataset.key === data.removed)?.remove();
      lastPanel = null;
    } else if ((changed || list.childElementCount <= data.page_size) && data.panel !== lastPanel) {
      list.innerHTML = data.panel;
      lastPanel = data.panel;
    }
    syncList();
    list.scrollTop = previous;
    if (schedule && data.confirmations !== undefined && data.confirmations !== lastSchedule) {
      const hadFocus = schedule.contains(focused);
      const previousRow = focused.closest('.carryover');
      const sibling = previousRow?.nextElementSibling || previousRow?.previousElementSibling;
      schedule.innerHTML = data.confirmations;
      lastSchedule = data.confirmations;
      if (hadFocus) {
        const rows = [...schedule.querySelectorAll('.carryover')];
        const replacement = rows.find(el => el.dataset.key === key)
          || rows.find(el => el.dataset.key === sibling?.dataset.key);
        (replacement?.querySelector(focused.tagName) || bell).focus({preventScroll:true});
      }
      document.querySelector('.agenda h2 em').textContent = Number(schedule.dataset.today) + data.count;
      const empty = schedule.nextElementSibling;
      if (empty) empty.hidden = data.count > 0;
    }
    if (!panel.hidden && (!focused.isConnected || focused.hidden)) {
      const row = [...list.children].find(el => el.dataset.key === key);
      const next = row?.querySelector(focused.matches('button') ? 'button' : 'a');
      (next || panel).focus({preventScroll:true});
    }
  }
  function refresh(action, keys, append = false) {
    // Keep reads and quick successive deletes in order, including on slow networks.
    const snapshot = list.dataset.snapshot;
    requests = requests.then(() => request(action, keys, append, snapshot));
  }
  async function request(action, keys, append, snapshot) {
    const options = {};
    const params = new URLSearchParams();
    if (append) {
      params.set('offset', list.childElementCount);
      snapshot = list.dataset.snapshot;
    }
    if (schedule && action !== 'read') params.set('schedule', '1');
    if (snapshot && action !== 'read') params.set('snapshot', snapshot);
    if (action) {
      options.method = 'POST';
      options.body = new URLSearchParams({action, csrfmiddlewaretoken:bell.dataset.token});
      for (const key of keys) options.body.append('key', key);
      options.keepalive = action === 'read';
    }
    try {
      const response = await fetch('/notifications/' + (params.size ? '?' + params : ''), options);
      if (!response.ok || response.redirected) throw new Error();
      const data = await response.json();
      update(data);
      if (data.conflict) {
        showError('Notifications changed. Review the updated list before deleting all.');
      }
    } catch (e) {
      if (e.name === 'AbortError' || (!action && panel.hidden)) return;
      if (append) more.hidden = false;
      showError('Could not update notifications. Refresh and try again.');
    } finally {
      if (append) {
        loadingMore = false;
        list.removeAttribute('aria-busy');
      }
    }
  }
  function showError(message) {
    error.textContent = message;
    error.hidden = false;
    clearTimeout(errorTimer);
    errorTimer = setTimeout(() => error.hidden = true, 5000);
  }
  bell.addEventListener('click', () => {
    if (!panel.hidden) return close();
    panel.hidden = false;
    bell.setAttribute('aria-expanded','true');
    syncList();
    list.scrollTop = 0;
    position();
    panel.focus({preventScroll:true});
    refresh();
  });
  document.addEventListener('click', event => {
    if (bell.contains(event.target)) return;
    const inside = panel.contains(event.target);
    if (!inside) close();
    if (!inside && !schedule?.contains(event.target)) return;
    if (event.target.closest('[data-close-notices]')) return close(true);
    const row = event.target.closest('[data-key]');
    const action = event.target.closest('[data-action]')?.dataset.action;
    if (action === 'delete-all') refresh(action, []);
    else if (action) refresh(action, [row.dataset.key]);
    if (event.target.closest('a')) {
      if (row?.dataset.state === 'unread') pending.add(row.dataset.key);
      close(inside);
    }
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !panel.hidden) close(true);
  });
  document.addEventListener('focusin', event => {
    if (!panel.hidden && event.target !== bell && !panel.contains(event.target)) close();
  });
  phone.addEventListener('change', placeBell);
  placeBell();
  window.addEventListener('resize', position);
  window.addEventListener('scroll', () => { if (!phone.matches) close(); });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      observer.disconnect();
      sendReads();
    } else refresh();
  });
  setInterval(() => { if (!document.hidden) refresh(); }, 120000);
  if (!document.querySelector('.dashboard')) refresh();
})();

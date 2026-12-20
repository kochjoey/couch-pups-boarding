// Load the same server-rendered pages, form errors and actions as standalone records.
const recordDialog = document.getElementById('schedule-dialog');
if (recordDialog?.showModal) {
  const content = recordDialog.querySelector('.event-content');
  const title = recordDialog.querySelector('h2');
  const subtitle = recordDialog.querySelector('.record-subtitle');
  const close = recordDialog.querySelector('[data-close]');
  const error = recordDialog.querySelector('[role=alert]');
  let request, current, careTask, changed = false;

  function display(view, url, task, submitted) {
    const sameTask = task && task === careTask;
    const scroll = sameTask ? content.scrollTop : 0;
    const failed = view.querySelector('.notice.error');
    if (sameTask && task === 'medications') {
      // Recording one dose must not clear notes typed for other dogs.
      for (const field of content.querySelectorAll('input[name=note]')) {
        if (!field.value || (field.form === submitted && !failed)) continue;
        const next = view.querySelector('form[action="' + field.form.getAttribute('action') + '"] input[name=note]');
        if (next) next.value = field.value;
      }
    }
    careTask = task;
    current = url;
    const heading = view.querySelector('.heading');
    title.textContent = heading.querySelector('h1').textContent;
    subtitle.replaceChildren(...heading.querySelectorAll('p'));
    heading.querySelector('h1').parentElement.remove();
    if (!heading.querySelector('.actions').childElementCount) heading.remove();
    for (const link of view.querySelectorAll('a[href$="/invoice/"]')) {
      link.target = '_blank';
      link.rel = 'noopener';
    }
    recordDialog.classList.toggle('narrow-record', url.pathname.startsWith('/meet/'));
    recordDialog.classList.toggle('care-dialog', Boolean(task));
    content.replaceChildren(view);
    if (task === 'medications') {
      scheduleDoseRefresh(view.querySelector('#dose-status'), () => {
        if (!content.hasAttribute('aria-busy')) load(url, null, task);
      });
    }
    view.dispatchEvent(new Event('record-opened', {bubbles:true}));
    enhanceRecordForms(view);
    content.scrollTop = failed ? 0 : scroll;
    title.focus({preventScroll:true});
    const invalid = view.querySelector('.errorlist');
    if (invalid) invalid.scrollIntoView({block:'center'});
  }

  async function load(url, body, task, submitted) {
    if (close.disabled) return;
    request?.abort();
    request = new AbortController();
    const {signal} = request;
    error.replaceChildren();
    close.disabled = Boolean(body);
    content.setAttribute('aria-busy', 'true');
    try {
      const headers = {'X-Record-Dialog':'1'};
      if (task) headers['X-Care-Task'] = task;
      const response = await fetch(url, {
        headers, method:body ? 'POST' : 'GET', body, signal
      });
      if (signal.aborted) return;
      if (response.status === 204) {
        changed = true;
        recordDialog.close();
        return;
      }
      const destination = new URL(response.url);
      if (destination.pathname === '/login/') {
        location.assign(destination);
        return;
      }
      if (!response.ok) throw new Error();
      if (body && response.redirected) changed = true;
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
      if (signal.aborted) return;
      const view = doc.querySelector('[data-record-view]');
      if (!view) throw new Error();
      display(view, destination, task, submitted);
    } catch {
      if (signal.aborted) return;
      const fallback = document.createElement('a');
      fallback.href = current || url;
      fallback.textContent = 'Open full page';
      error.append(body ? 'Save could not be confirmed. Check the record before trying again. ' :
        'Unable to load details. ', fallback);
      if (body) changed = true;
    } finally {
      if (!signal.aborted) {
        close.disabled = false;
        content.removeAttribute('aria-busy');
      }
    }
  }

  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
    if (content.contains(event.target)) {
      const link = event.target.closest('a[href]');
      if (!link) return;
      const url = new URL(link.href);
      if (url.origin !== location.origin || !/^\/(?:stay|meet|dog|entry)\/\d+\/(?:edit\/|payment\/|(?:vaccine|medication)\/(?:new|\d+)\/)?$/.test(url.pathname)) return;
      event.preventDefault();
      load(url);
      return;
    }
    const link = event.target.closest('a[data-event], a[data-care-task]') ||
      event.target.closest('[data-upcoming] tbody tr')?.querySelector('a[data-event]');
    if (!link) return;
    event.preventDefault();
    title.textContent = 'Loading details…';
    recordDialog.showModal();
    load(new URL(link.href), null, link.dataset.careTask);
  });
  content.addEventListener('submit', event => {
    if (event.defaultPrevented) return;
    event.preventDefault();
    if (content.hasAttribute('aria-busy')) return;
    const form = event.target;
    const url = new URL(form.getAttribute('action') || current, current);
    load(url, new FormData(form, event.submitter), careTask, form);
  });
  recordDialog.addEventListener('cancel', event => {
    if (close.disabled) event.preventDefault();
  });
  recordDialog.addEventListener('close', () => {
    request?.abort();
    current = careTask = null;
    content.replaceChildren();
    subtitle.replaceChildren();
    error.replaceChildren();
    // Re-fetch the original URL with its month, filters and pagination intact.
    if (changed) location.reload();
  });
}

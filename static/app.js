const menu = document.querySelector('#menu');
menu?.addEventListener('click', () => {
  menu.setAttribute('aria-expanded', document.body.classList.toggle('open'));
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && document.body.classList.contains('open')) menu.click();
});
// Start with a clear top edge and show the bottom fade until the last link is visible.
const sidebarNav = document.querySelector('#sidebar nav');
if (sidebarNav?.lastElementChild && 'IntersectionObserver' in window) {
  sidebarNav.addEventListener('scroll', () => {
    sidebarNav.classList.add('scrolled');
    sidebarNav.classList.toggle('past-start', sidebarNav.scrollTop > 0);
  }, {passive:true});
  const edge = new IntersectionObserver(([item]) => {
    sidebarNav.classList.toggle('at-end', item.intersectionRatio >= 1);
  }, {root:sidebarNav, threshold:1});
  edge.observe(sidebarNav.lastElementChild);
}
const zone = document.querySelector('#detect');
if (zone) {
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (Array.from(zone.options).some(option => option.value === local)) zone.value = local;
}
for (const button of document.querySelectorAll('.copy')) {
  button.addEventListener('click',async () => {
    const field = button.form.querySelector('[readonly]');
    field.select();
    try {await navigator.clipboard.writeText(field.value); button.textContent = 'Copied';}
    catch {button.textContent = 'Select & copy';}
  });
}
document.addEventListener('submit', event => {
  if (!event.defaultPrevented && event.target.matches('.care form')) sessionStorage.setItem('careScroll', window.scrollY);
});
if (document.querySelector('.care') && sessionStorage.getItem('careScroll') !== null) {
  const top = Number(sessionStorage.getItem('careScroll'));
  sessionStorage.removeItem('careScroll');
  window.addEventListener('load', () => requestAnimationFrame(() => window.scrollTo(0,top)));
}
// A fast double tap should never submit the same payment twice.
document.addEventListener('submit', event => {
  const form = event.target;
  if (event.defaultPrevented || !form.matches('form[method=post]')) return;
  if (form.dataset.busy) event.preventDefault();
  else form.dataset.busy = 'true';
});
window.addEventListener('pageshow', () => {
  for (const form of document.forms) delete form.dataset.busy;
});
document.querySelector('#print')?.addEventListener('click', () => window.print());
document.querySelector('#copy-command')?.addEventListener('click', async event => {
  const button=event.currentTarget;
  const command=document.querySelector('#setup-command');
  try {
    await navigator.clipboard.writeText(command.textContent);
    button.textContent='Copied';
  } catch {
    const range=document.createRange();
    range.selectNodeContents(command);
    const selection=window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    button.textContent=document.execCommand('copy') ? 'Copied' : 'Selected · copy now';
  }
});

document.querySelector('#add-fee')?.addEventListener('click', () => {
  const count = document.querySelector('#id_fees-TOTAL_FORMS');
  const template = document.querySelector('#fee-template');
  const row = template.content.cloneNode(true);
  for (const node of row.querySelectorAll('[name], [id], [for]')) {
    for (const attr of ['name', 'id', 'for']) {
      if (node.hasAttribute(attr)) node.setAttribute(attr, node.getAttribute(attr).replace('__prefix__',count.value));
    }
  }
  count.value = Number(count.value) + 1;
  document.querySelector('#fee-list').append(row);
  document.querySelector("#fee-list").lastElementChild.dispatchEvent(new Event("fee-added",{bubbles:true}));
  document.querySelector('#fee-list .fee-row:last-child select').focus();
});


// Share keyboard navigation, debouncing and cancellation across profile lookups.
function profileLookup(type, url, choose, describe, emptyMessage, selectedDogs) {
  const query = document.getElementById(type + '-query');
  const results = document.getElementById(type + '-options');
  const status = document.getElementById(type + '-result');
  let active = -1;
  let timer, request;

  function close() {
    clearTimeout(timer);
    request?.abort();
    active = -1;
    results.replaceChildren();
    results.hidden = true;
    query.setAttribute('aria-expanded', 'false');
    query.removeAttribute('aria-activedescendant');
  }
  function clear() {
    close();
    query.value = '';
    query.setCustomValidity('');
    status.textContent = '';
  }
  async function search(text) {
    request = new AbortController();
    const {signal} = request;
    const body = new URLSearchParams({q:text, csrfmiddlewaretoken:query.form.elements.csrfmiddlewaretoken.value});
    if (selectedDogs) {
      for (const id of selectedDogs.querySelectorAll('input')) body.append('dogs', id.value);
    }
    try {
      const response = await fetch(url, {method:'POST', body, signal});
      if (!response.ok || response.redirected) throw new Error();
      const {matches} = await response.json();
      if (signal.aborted) return;
      if (!matches.length) {
        status.textContent = emptyMessage();
        return;
      }
      matches.forEach((item, i) => {
        const option = document.createElement('div');
        option.id = type + '-option-' + i;
        option.setAttribute('role','option');
        const name = document.createElement('strong');
        name.textContent = item.name;
        option.append(name, ' · ' + describe(item));
        option.addEventListener('click', () => choose(item));
        results.append(option);
      });
      results.hidden = false;
      query.setAttribute('aria-expanded','true');
      status.textContent = '';
    } catch {
      if (!signal.aborted) status.textContent = 'Search unavailable. Try again or refresh to sign in.';
    }
  }
  function lookup() {
    close();
    status.textContent = '';
    const text = query.value.trim();
    query.setCustomValidity(text ? 'Choose a suggestion or clear the search.' : '');
    if (text) timer = setTimeout(() => search(text), 150);
  }
  query.addEventListener('input', lookup);
  query.addEventListener('focus', lookup);
  results.addEventListener('mousedown', e => e.preventDefault());
  query.addEventListener('blur', close);
  query.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      e.preventDefault();
      results.children[Math.max(0,active)]?.click();
    } else if (e.key === 'Escape') {
      close();
    } else if (['ArrowDown','ArrowUp'].includes(e.key) && !results.hidden) {
      e.preventDefault();
      const options = results.children;
      const delta = e.key === 'ArrowDown' ? 1 : -1;
      active = active < 0 && delta < 0 ? options.length-1 : (active+delta+options.length)%options.length;
      for (const option of options) option.setAttribute('aria-selected', option === options[active]);
      query.setAttribute('aria-activedescendant', options[active].id);
      options[active].scrollIntoView({block:'nearest'});
    }
  });
  return clear;
}


for (const dropdown of document.querySelectorAll('.add-event')) {
  document.addEventListener('click', event => {
    if (!dropdown.contains(event.target)) dropdown.open = false;
  });
  dropdown.addEventListener('focusout', event => {
    if (event.relatedTarget && !dropdown.contains(event.relatedTarget)) dropdown.open = false;
  });
  dropdown.addEventListener('keydown', event => {
    if (event.key === 'Escape' && dropdown.open) {
      dropdown.open = false;
      dropdown.querySelector('summary').focus();
    }
  });
}

// Only normalize well-formed US amounts. Leave ambiguous input visible for correction.
const dollars = new Intl.NumberFormat('en-US', {style: 'currency', currency: 'USD'});
function amountInCents(raw) {
  const match = raw.trim().match(/^\$?\s*((?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{0,2})?|\.\d{1,2})$/);
  if (!match) return null;
  const amount = Number(match[1].replaceAll(',', ''));
  return amount < 100000000 ? Math.round(amount * 100) : null;
}
document.addEventListener('focusout', event => {
  if (!event.target.matches('input[data-usd]')) return;
  const cents = amountInCents(event.target.value);
  if (cents !== null) event.target.value = dollars.format(cents / 100);
});

// Refresh just the checklist at the next scheduled dose, without losing a note in progress.
function scheduleDoseRefresh(panel, refreshDialog) {
  if (!panel?.dataset.refresh) return;
  function deferWhileEditing() {
    const editing = panel.querySelector('form:focus-within') ||
      Array.from(panel.querySelectorAll('input[name=note]')).some(input => input.value);
    if (editing) setTimeout(refresh, 15000);
    return editing;
  }
  async function refresh() {
    try {
      if (!panel.isConnected || deferWhileEditing()) return;
      if (refreshDialog) return refreshDialog();
      const response = await fetch(location.href);
      if (response.redirected) return;
      if (!response.ok) throw new Error();
      const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
      const updated = doc.getElementById(panel.id);
      if (!updated || !panel.isConnected || deferWhileEditing()) return;
      panel.replaceWith(updated);
      scheduleDoseRefresh(updated);
    } catch {
      setTimeout(refresh, 30000);
    }
  }
  setTimeout(refresh, Number(panel.dataset.refresh) * 1000);
}
scheduleDoseRefresh(document.querySelector('#dose-status, #care-doses'));

// Trim the edges of user-entered text only. Keep passwords and internal spacing intact.
function trimField(field) {
  if (field.readOnly || field.disabled) return;
  if (field instanceof HTMLTextAreaElement || (field instanceof HTMLInputElement &&
      (['text', 'email', 'tel', 'url', 'search'].includes(field.type) || field.name === 'token'))) {
    if (field.value !== field.value.trim()) field.value = field.value.trim();
  }
}
document.addEventListener('focusout', event => trimField(event.target));
document.addEventListener('keydown', event => {
  if (event.key === 'Enter' && event.target instanceof HTMLInputElement) trimField(event.target);
});
document.addEventListener('submit', event => {
  for (const field of event.target.elements) trimField(field);
}, true);


const entryCategories = document.querySelector('#entry-categories');
if (entryCategories) {
  const categories = JSON.parse(entryCategories.textContent);
  const kind = document.querySelector('#id_kind');
  const category = document.querySelector('select[name="category"]');
  const receipt = document.querySelector('#id_receipt');
  function showReceipt() {
    receipt.disabled = kind.value !== 'Expense';
    receipt.closest('.field').hidden = receipt.disabled && !receipt.closest('.field').querySelector('.errorlist');
  }
  showReceipt();
  kind.addEventListener('change', () => {
    showReceipt();
    category.replaceChildren(new Option('Select category', ''),
      ...categories[kind.value].map(value => new Option(value, value)),
      new Option('Other…', '__custom__'));
    category.form.elements.category_custom.value = '';
  });
}

document.querySelectorAll('[data-upcoming]').forEach(section => {
  const key = section.dataset.upcoming;
  section.addEventListener('click', event => {
    const link = event.target.closest('.upcoming-pages a[href]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    load(new URL(link.href));
  });
  section.addEventListener('change', event => {
    if (!event.target.matches('.range select')) return;
    const target = new URL(location.href);
    target.searchParams.set(key, '1');
    target.hash = section.id;
    load(target, new FormData(event.target.form));
  });
  async function load(target, body) {
    if (section.hasAttribute('aria-busy')) return;
    section.setAttribute('aria-busy', 'true');
    section.querySelector('select').disabled = true;
    try {
      const response = await fetch(target, {
        method: body ? 'POST' : 'GET', body, headers: {'X-Dashboard-Section': key}
      });
      if (!response.ok || response.redirected || response.headers.get('X-Dashboard-Section') !== key) {
        location.assign(target);
        return;
      }
      section.innerHTML = await response.text();
      // Merge with the latest address, even if a different section loaded mid-request.
      const current = new URL(location.href);
      current.searchParams.set(key, target.searchParams.get(key));
      current.hash = target.hash;
      history.replaceState(history.state, '', current);
      document.querySelectorAll('.upcoming-pages a[href]').forEach(other => {
        const url = new URL(current);
        const ownKey = other.closest('[data-upcoming]').dataset.upcoming;
        const destination = new URL(other.href);
        url.searchParams.set(ownKey, destination.searchParams.get(ownKey));
        url.hash = destination.hash;
        other.href = url;
      });
      section.querySelector(body ? '.range select' : '[aria-current="page"]')?.focus({preventScroll:true});
    } catch {
      location.assign(target);
    } finally {
      section.removeAttribute('aria-busy');
    }
  }
});

// A backdrop click targets the dialog itself. Ignore padding and drags from inside.
for (const dialog of document.querySelectorAll('dialog')) {
  let startedOutside = false;
  function outside(event) {
    if (event.target !== dialog) return false;
    const box = dialog.getBoundingClientRect();
    return event.clientX < box.left || event.clientX >= box.right ||
      event.clientY < box.top || event.clientY >= box.bottom;
  }
  dialog.addEventListener('pointerdown', event => {
    startedOutside = event.button === 0 && outside(event);
  });
  dialog.addEventListener('click', event => {
    if (startedOutside && outside(event)) dialog.querySelector('[data-close]')?.click();
    startedOutside = false;
  });
  for (const button of dialog.querySelectorAll('[data-close]')) {
    button.addEventListener('click', () => dialog.close());
  }
}

for (const form of document.querySelectorAll('.dashboard-form')) {
  const dialog = form.closest('dialog');
  const list = form.querySelector('.widget-list');
  const original = Array.from(list.children);
  function updateButtons() {
    for (const row of list.children) {
      row.querySelector('[data-move="-1"]').disabled = !row.previousElementSibling;
      row.querySelector('[data-move="1"]').disabled = !row.nextElementSibling;
    }
  }
  updateButtons();
  list.addEventListener('click', event => {
    const button = event.target.closest('[data-move]');
    if (!button) return;
    const row = button.closest('.widget');
    if (button.dataset.move === '-1') row.previousElementSibling.before(row);
    else row.nextElementSibling.after(row);
    updateButtons();
    (button.disabled ? row.querySelector('[data-move]:enabled') : button).focus({preventScroll:true});
    row.scrollIntoView({block:'nearest'});
    const position = Array.from(list.children).indexOf(row) + 1;
    form.querySelector('[role=status]').textContent =
      row.querySelector('label').textContent.trim() + ', position ' + position + ' of ' + list.children.length;
  });
  if (!dialog?.showModal) continue;
  for (const trigger of document.querySelectorAll('[data-customize]')) {
    trigger.addEventListener('click', event => {
      event.preventDefault();
      dialog.showModal();
      form.querySelector('.preferences').scrollTop = 0;
    });
  }
  dialog.addEventListener('close', () => {
    form.reset();
    list.replaceChildren(...original);
    updateButtons();
  });
}

function enhanceRecordForms(root) {
  for (const form of root.querySelectorAll('form.confirm')) {
    form.addEventListener('submit', e => {
      if (!confirm(form.querySelector('button:not([type=button])').textContent.trim() + '?')) e.preventDefault();
    });
  }

  const service = root.querySelector('#id_service');
  if (service && root.querySelector('#nightly')) {
    function changeService(event) {
      const day = service.value === 'Daycare';
      const end = root.querySelector('#id_end');
      end.closest('.field').hidden = day;
      end.disabled = day;
      end.required = !day;
      root.querySelector('#nightly').hidden = day;
      root.querySelector('#dayrate').hidden = !day;
      const extras = root.querySelector('#daycare-dates');
      if (extras) {
        extras.hidden = !day;
        extras.querySelector('input').disabled = !day;
      }
      for (const field of service.form.querySelectorAll('[data-boarding-earliest]')) {
        const data = field.dataset;
        const previous = data[data.prefill];
        const source = day ? 'daycare' : 'boarding';
        data.earliest = data[source+'Earliest'];
        data.latest = data[source+'Latest'];
        data.hoursWarning = data[source+'HoursWarning'];
        if (event && data.prefill && (data.iso ?? field.value) === previous) {
          field.value = data[data.prefill];
          field.dispatchEvent(new Event('input'));
          field.dispatchEvent(new Event('blur'));
        }
        field.dispatchEvent(new Event('change'));
      }
    }
    service.addEventListener('change', changeService);
    changeService();
  }

  // Show advisory times without setting HTML min/max, which would block exceptions.
  for (const field of root.querySelectorAll('input[data-hours-warning]')) {
    const hint = document.createElement('span');
    hint.id = field.id + '-hours';
    hint.className = 'hours-warning';
    hint.setAttribute('role', 'status');
    const header = field.closest('.checkout')?.closest('.heading');
    (header || field.closest('.picker-field') || field).after(hint);
    field.setAttribute('aria-describedby', [field.getAttribute('aria-describedby'), hint.id].filter(Boolean).join(' '));
    function checkHours() {
      const {earliest, latest, hoursWarning} = field.dataset;
      const value = field.dataset.iso ?? field.value.slice(0, 5);
      const outside = value && ((earliest && value < earliest) || (latest && value > latest));
      hint.textContent = outside ? hoursWarning + ' You can still save.' : '';
    }
    field.addEventListener('input', checkHours);
    field.addEventListener('change', checkHours);
    checkHours();
  }

  // Format pasted and completed North American numbers without moving the caret while typing.
  for (const field of root.querySelectorAll('input[type=tel]')) {
    function formatPhone() {
      const parts = field.value.trim().match(/^(?:\+?1[\s.\-]*)?\(?(\d{3})\)?[\s.\-]*(\d{3})[\s.\-]*(\d{4})(?:\s*(?:ext\.?|x|#)\s*(\d+))?$/i);
      if (!parts) return;
      const [, area, prefix, line, extension] = parts;
      const value = '(' + area + ') ' + prefix + '-' + line + (extension ? ' ext. ' + extension : '');
      if (value.length <= field.maxLength) field.value = value;
    }
    field.addEventListener('blur', formatPhone);
    field.addEventListener('input', event => {
      if (event.inputType === 'insertFromPaste') formatPhone();
    });
  }

  const dogQuery = root.querySelector('#dog-query');
  if (dogQuery) {
    const chosen = root.querySelector('#chosen-dogs');
    const clear = profileLookup('dog', '/stay/dogs/', addDog,
      dog => dog.owner + (dog.breed ? ' · ' + dog.breed : ''),
      () => chosen.childElementCount ? 'No other matching dogs in this household.' : 'No matching dogs.', chosen);
    const vaccinePanel = document.getElementById('booking-vaccines');
    const {start, end, extra_dates: extras} = dogQuery.form.elements;
    let timer, check;
    function checkVaccines() {
      if (!vaccinePanel) return;
      root.querySelector('#quote-vaccines')?.remove();
      clearTimeout(timer);
      check?.abort();
      vaccinePanel.replaceChildren();
      if (!chosen.childElementCount) return;
      timer = setTimeout(async () => {
        if (!dogQuery.isConnected) return;
        const iso = field => field.dataset.iso ?? field.value;
        const days = service.value === 'Daycare' ? (extras?.value || '').split(',') : [iso(end)];
        days.push(iso(start));
        const through = days.filter(d => /^\d{4}-\d{2}-\d{2}$/.test(d)).sort().pop() || '';
        const body = new URLSearchParams({through, csrfmiddlewaretoken:dogQuery.form.elements.csrfmiddlewaretoken.value});
        for (const input of chosen.querySelectorAll('input')) body.append('dogs',input.value);
        check = new AbortController();
        const {signal} = check;
        try {
          const response = await fetch('/stay/vaccines/', {method:'POST', body, signal});
          if (!response.ok || response.redirected) throw new Error();
          const {warnings} = await response.json();
          if (signal.aborted) return;
          for (const message of warnings) {
            const row = document.createElement('div');
            row.textContent = message;
            vaccinePanel.append(row);
          }
        } catch {
          if (!signal.aborted) vaccinePanel.textContent = 'Use Preview price to check vaccination records.';
        }
      }, 180);
    }
    for (const field of [start, end, extras]) field?.addEventListener('input', checkVaccines);
    service.addEventListener('change', checkVaccines);
    function syncDogs(initial = false) {
      // A price preview has already checked the current dogs and dates.
      if (!initial || !dogQuery.form.querySelector('.bill')) checkVaccines();
      clear();
      dogQuery.required = !chosen.childElementCount;
      dogQuery.placeholder = dogQuery.required ? 'Search by dog or owner name' : 'Search for another dog in this household';
    }
    function addDog(dog) {
      const chip = document.createElement('div');
      chip.className = 'chosen-dog';
      const id = document.createElement('input');
      id.type = 'hidden';
      id.name = 'dogs';
      id.value = dog.id;
      const name = document.createElement('strong');
      name.textContent = dog.name;
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.textContent = '×';
      remove.setAttribute('aria-label', 'Remove ' + dog.name);
      chip.append(id, name, ' · ' + dog.owner, remove);
      chosen.append(chip);
      syncDogs();
      dogQuery.focus();
    }
    chosen.addEventListener('click', event => {
      const remove = event.target.closest('button');
      if (!remove) return;
      remove.parentElement.remove();
      syncDogs();
      dogQuery.focus();
    });
    syncDogs(true);
  }

  for (const total of root.querySelectorAll('.payment-total')) {
    const form = total.closest('form');
    const {amount, tip, record} = form.elements;
    const {use_credit: apply, credit_amount: credit, balance} = form.elements;
    if (apply) {
      const panel = form.querySelector('.apply-credit');
      const available = amountInCents(panel.dataset.available);
      const due = amountInCents(balance.value);
      let lastDefault = due;
      function recalculate(event) {
        const fields = panel.querySelector('.credit-fields');
        fields.hidden = credit.disabled = !apply.checked;
        const used = apply.checked ? amountInCents(credit.value) : 0;
        const valid = used !== null && used <= Math.min(available, due) && (!apply.checked || used > 0);
        credit.setCustomValidity(valid ? '' : 'Enter a positive credit up to the available amount and booking balance.');
        const after = due - used;
        panel.querySelector('[data-after-credit]').textContent = valid ? dollars.format(after/100) : '—';
        panel.querySelector('[data-credit-left]').textContent = valid ?
          dollars.format((available-used)/100)+' owner credit will remain.' : 'Check the credit amount.';
        if (!valid) return;
        if (event && amountInCents(amount.value) === lastDefault) amount.value = dollars.format(after/100);
        lastDefault = after;
        form.querySelector('[data-payment-label]').textContent = after ? 'Record a payment or tip' : 'Record a tip';
        form.querySelector('.skip-payment').textContent = after ?
          'You can check out now and record the payment later.' : 'Credit covers the balance. No payment needed.';
      }
      apply.addEventListener('input',recalculate);
      credit.addEventListener('input',recalculate);
      recalculate();
    }
    function updatePayment() {
      if (record) {
        const fields = form.querySelector('.payment-inputs');
        fields.disabled = fields.hidden = !record.checked;
        form.querySelector('.skip-payment').hidden = record.checked;
        form.querySelector('[type="submit"]').textContent = record.checked ? 'Record & check out' : 'Confirm checkout';
      }
      const base = amountInCents(amount.value);
      const extra = tip.value.trim() ? amountInCents(tip.value) : 0;
      total.hidden = base === null || extra === null;
      total.querySelector('strong').textContent = total.hidden ? '' : dollars.format((base + extra) / 100);
    }
    form.addEventListener('input', updatePayment);
    if (root === document) window.addEventListener('pageshow', updatePayment);
    updatePayment();
  }

  for (const type of ['owner', 'co_owner']) {
    const ownerPicker = document.getElementById(type + '-picker');
    if (!ownerPicker) continue;
    const primary = type === 'owner';
    const query = document.getElementById(type + '-query');
    const id = query.form.elements[type];
    const surname = query.form.elements.last_name;
    const chosen = document.getElementById('chosen-' + type);
    const dialog = primary && document.getElementById('owner-dialog');
    const clear = profileLookup(type, '/dog/owners/', choose, owner => owner.phone,
      () => dialog ? 'No matches. Use + New owner to add someone.' : 'No matching owners.');
    let autoFill = primary && ownerPicker.hasAttribute('data-new-dog') &&
      (!surname.value || surname.value === chosen.dataset.surname);
    surname.addEventListener('input', () => { autoFill = false; });

    function choose(owner) {
      clear();
      id.value = owner.id;
      chosen.querySelector('strong').textContent = owner.name;
      chosen.querySelector('span').textContent = owner.phone;
      chosen.hidden = false;
      query.required = false;
      query.closest('.dog-lookup').hidden = true;
      if (autoFill) surname.value = owner.surname;
      if (primary) query.form.elements.first_name.focus();
      else chosen.querySelector("button").focus();
    }
    chosen.querySelector('button').addEventListener('click', () => {
      id.value = '';
      if (autoFill) surname.value = '';
      chosen.hidden = true;
      query.closest('.dog-lookup').hidden = false;
      query.required = primary;
      query.focus();
    });

    if (dialog && dialog.showModal) {
      const form = dialog.querySelector('form');
      const submit = form.querySelector('[type=submit]');
      const error = dialog.querySelector('[role=alert]');
      document.getElementById('open-owner').addEventListener('click', e => {
        e.preventDefault();
        dialog.showModal();
        form.elements['new-first_name'].focus();
      });
      dialog.addEventListener('cancel', e => {
        if (submit.disabled) e.preventDefault();
      });
      form.addEventListener('submit', async event => {
        event.preventDefault();
        if (submit.disabled) return;
        error.hidden = true;
        for (const button of form.querySelectorAll('button')) button.disabled = true;
        try {
          const response = await fetch(form.action, {method:'POST', body:new FormData(form)});
          if (response.redirected) throw new Error();
          const result = await response.json();
          if (result.errors) {
            const messages = [];
            for (const [key, problems] of Object.entries(result.errors)) {
              const field = form.elements['new-' + key];
              const label = field?.labels[0]?.textContent || '';
              for (const problem of problems) messages.push(label + ' ' + problem.message);
            }
            error.textContent = messages.join(' ');
            error.hidden = false;
            form.elements['new-' + Object.keys(result.errors)[0]]?.focus();
          } else if (response.ok && result.id) {
            dialog.close();
            choose(result);
            form.reset();
          } else throw new Error();
        } catch {
          error.textContent = 'Could not confirm the save. Search for the owner before trying again.';
          error.hidden = false;
        } finally {
          for (const button of form.querySelectorAll('button')) button.disabled = false;
        }
      });
    }
  }
}
enhanceRecordForms(document);

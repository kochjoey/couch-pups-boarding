for (const period of document.querySelectorAll('[data-jump]')) {
  period.addEventListener('change', () => {
    location.search = new URLSearchParams({month: period.value, range: period.dataset.jump, view: period.dataset.view});
  });
}

for (const list of document.querySelectorAll('[data-list]')) {
  const search = list.querySelector('[data-search]');
  if (!search) continue;
  const type = list.querySelector('[data-type]');
  const count = list.querySelector('[data-count]');
  const more = list.querySelector('[data-more]');
  const items = [...list.querySelectorAll('[data-item]')].map(row => ({
    row, text:row.textContent.toLowerCase().replace(/\s+/g, ' ')
  }));
  let limit = 12;
  let period = null;
  const clear = list.querySelector('[data-clear]');
  const chart = document.querySelector('[data-chart]');
  if (clear && chart) {
    chart.addEventListener('periodchange', ({detail}) => {
      period = detail;
      clear.hidden = !period;
      clear.textContent = period ? period.title + ' × Clear date filter' : '';
      filter();
    });
    clear.addEventListener('click', () => {
      chart.querySelector('.bar-pair[aria-pressed="true"]')?.click();
      search.focus();
    });
  }
  function update() {
    const q = search.value.trim().toLowerCase();
    let found = 0;
    for (const {row,text} of items) {
      const matches = (!period || period.index === row.dataset.period) &&
        (!type?.value || row.dataset.kind === type.value) && text.includes(q);
      if (matches) found++;
      row.hidden = !matches || found > limit;
    }
    if (count) count.textContent = found;
    list.querySelector('[data-no-match]').hidden = found !== 0;
    more.hidden = found <= limit;
    if (!more.hidden) more.textContent = 'Show more (' + (found - limit) + ' remaining)';
  }
  function filter() {
    limit = 12;
    update();
  }
  search.addEventListener('input', filter);
  type?.addEventListener('change', filter);
  more.addEventListener('click', () => {
    limit += 12;
    update();
  });
  window.addEventListener('pageshow', update);
  update();
}

for (const form of document.querySelectorAll('[data-daycare-payment]')) {
  const visits = [...form.querySelectorAll('[name=visits]')];
  const weeks = [...form.querySelectorAll('[data-week]')];
  const all = form.querySelector('[data-select-all]');
  const amount = form.elements.amount;
  const remaining = form.querySelector('[data-remaining]');
  const fmt = cents => dollars.format(cents/100);
  let lastTotal = null;

  function update(selectionChanged) {
    const selected = visits.filter(item => item.checked);
    const due = selected.reduce((sum, item) => sum + amountInCents(item.dataset.due), 0);
    for (const week of weeks) {
      const days = [...week.closest('fieldset').querySelectorAll('[name=visits]')];
      week.checked = days.every(day => day.checked);
      week.indeterminate = !week.checked && days.some(day => day.checked);
    }
    all.textContent = selected.length === visits.length ? 'Clear selection' : 'Select all';
    form.querySelector('[data-count-selected]').textContent = selected.length + (selected.length===1 ? ' visit selected' : ' visits selected');
    form.querySelector('[data-selected-total]').textContent = fmt(due);
    if (selectionChanged && (!amount.value || amountInCents(amount.value) === lastTotal)) {
      amount.value = due ? fmt(due) : '';
      amount.dispatchEvent(new Event('input',{bubbles:true}));
    }
    lastTotal = due;
    const payment = amountInCents(amount.value);
    let unallocated = payment || 0;
    for (const item of visits) {
      const output = item.closest('label').querySelector('[data-applied]');
      if (!item.checked) {output.textContent='';continue;}
      const applied = Math.min(unallocated,amountInCents(item.dataset.due));
      unallocated -= applied;
      output.textContent = fmt(applied) + ' applied';
    }
    remaining.classList.toggle('warn',payment > due);
    remaining.textContent = !selected.length ? 'Choose visits to include.' :
      payment > due ? 'Payment exceeds the selected balance.' :
      fmt(due-(payment || 0)) + ' left on selected visits';
  }
  for (const item of visits) item.addEventListener('change',()=>update(true));
  for (const week of weeks) week.addEventListener('change',()=>{
    week.closest('fieldset').querySelectorAll('[name=visits]').forEach(item=>item.checked=week.checked);
    update(true);
  });
  all.addEventListener('click',()=>{
    const select = !visits.every(item => item.checked);
    visits.forEach(item=>item.checked=select);
    update(true);
  });
  amount.addEventListener('input',()=>update(false));
  window.addEventListener('pageshow',()=>update(false));
  update(false);
}

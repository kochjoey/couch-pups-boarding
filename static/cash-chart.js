for (const chart of document.querySelectorAll('[data-chart]')) {
  const buttons = [...chart.querySelectorAll('.bar-pair')];
  const labels = [...chart.querySelectorAll('[data-key]')];
  const totals = labels.map(label => label.textContent);
  const types = chart.querySelector('.chart-types');
  // Use the same heights and clickable periods as the bar chart.
  for (const line of chart.querySelectorAll('.cash-lines polyline')) {
    const selector = 'rect.' + line.classList[0];
    const points = buttons.map((button, i) => {
      const x = (i + 0.5) * 100 / buttons.length;
      const y = 100 - parseFloat(button.querySelector(selector).getAttribute('height'));
      return x + ',' + y;
    });
    line.setAttribute('points', points.join(' '));
  }
  function setType(type) {
    chart.classList.toggle('line-mode', type === 'line');
    for (const button of types.querySelectorAll('button')) {
      button.setAttribute('aria-pressed', button.dataset.chartType === type);
    }
  }
  let saved = types.querySelector('[aria-pressed=true]').dataset.chartType;
  let selectedType = saved;
  setType(saved);
  types.hidden = false;
  const error = document.createElement('p');
  error.className = 'warn';
  error.setAttribute('role', 'alert');
  types.addEventListener('click', async event => {
    const type = event.target.closest('button')?.dataset.chartType;
    if (!type || type === selectedType) return;
    error.remove();
    selectedType = type;
    setType(type);
    // Serialize writes so a slow response cannot overwrite a newer selection.
    if (types.hasAttribute('aria-busy')) return;
    types.setAttribute('aria-busy', 'true');
    try {
      while (selectedType !== saved) {
        const requested = selectedType;
        const body = new FormData(types);
        body.set('chart_type', requested);
        const response = await fetch(types.action, {method:'POST', body, keepalive:true});
        if (!response.ok || (await response.json()).chart_type !== requested) throw new Error();
        saved = requested;
      }
    } catch {
      selectedType = saved;
      setType(saved);
      error.textContent = 'Could not save your chart choice. Please try again.';
      types.parentElement.after(error);
    } finally {
      types.removeAttribute('aria-busy');
    }
  });

  let selected = null;
  function display(bar) {
    labels.forEach((label, i) => {
      label.textContent = bar ? bar.dataset[label.dataset.key] : totals[i];
    });
  }
  for (const button of buttons) {
    button.addEventListener('click', () => {
      selected = selected === button ? null : button;
      buttons.forEach(bar => bar.setAttribute('aria-pressed', bar === selected));
      display(selected);
      const link = chart.querySelector('.see-period');
      if (!link) return;
      link.hidden = !selected;
      link.textContent = selected ? 'See transactions for ' + selected.dataset.title + ' ↓' : '';
      chart.dispatchEvent(new CustomEvent('periodchange', {detail: selected && {
        index: String(buttons.indexOf(selected)), title: selected.dataset.title
      }}));
    });
    button.addEventListener('pointerenter', e => {
      if (e.pointerType === 'mouse') display(button);
    });
    button.addEventListener('pointerleave', () => display(selected));
    button.addEventListener('focus', () => display(button));
    button.addEventListener('blur', () => display(selected));
  }
}

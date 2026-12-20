// Share one dialog, keeping each dashboard section's date and filters independent.
{
  const picker = document.getElementById('period-picker');
  const current = picker.querySelector('[data-current]');
  const title = picker.querySelector('h2');
  const yearButton = picker.querySelector('[data-year]');
  const range = picker.querySelector('[data-years]');
  const back = picker.querySelector('[data-back]');
  const next = picker.querySelector('[data-next]');
  const grid = picker.querySelector('.period-options');
  let annual, selectedYear, selectedMonth, param, anchor;
  const months = ['January','February','March','April','May','June','July','August','September','October','November','December'];
  // Match the date bounds used by both calendars and reports.
  const min = 1900, max = 2200;
  let year, first, choosingYear;

  function targetFor(date) {
    const target = new URL(location.href);
    if (date) target.searchParams.set(param, date);
    else target.searchParams.delete(param);
    target.hash = anchor;
    return target;
  }

  function select(year, month) {
    picker.close();
    location.assign(targetFor(year + '-' + String(month).padStart(2,'0')));
  }

  function render() {
    title.textContent = choosingYear ? 'Choose year' : 'Choose month';
    yearButton.hidden = choosingYear;
    range.hidden = !choosingYear;
    yearButton.querySelector('span').textContent = year;
    range.textContent = first + ' – ' + (first + 11);
    const step = choosingYear ? '12 years' : 'year';
    back.setAttribute('aria-label', 'Previous ' + step);
    next.setAttribute('aria-label', 'Next ' + step);
    back.disabled = choosingYear ? first === min : year === min;
    next.disabled = choosingYear ? first + 11 === max : year === max;
    grid.replaceChildren();
    months.forEach((name, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      const optionYear = first + index;
      button.textContent = choosingYear ? optionYear : name.slice(0,3);
      if (!choosingYear) button.setAttribute('aria-label', name + ' ' + year);
      const active = choosingYear ? optionYear === year :
        year === selectedYear && selectedMonth === index + 1;
      button.setAttribute('aria-pressed', active);
      button.addEventListener('click', () => {
        if (annual) select(optionYear, 1);
        else if (!choosingYear) select(year, index + 1);
        else {
          year = optionYear;
          choosingYear = false;
          render();
          grid.children[selectedMonth - 1].focus();
        }
      });
      grid.append(button);
    });
  }

  function showYears() {
    choosingYear = true;
    first = Math.max(min, Math.min(max - 11, year - 8));
    render();
    grid.children[year - first].focus();
  }

  function move(direction) {
    if (choosingYear) first = Math.max(min, Math.min(max - 11, first + direction * 12));
    else year += direction;
    render();
  }

  current.addEventListener('click', () => picker.close());
  back.addEventListener('click', () => move(-1));
  next.addEventListener('click', () => move(1));
  yearButton.addEventListener('click', showYears);
  function openPicker(trigger) {
    ({param, anchor} = trigger.dataset);
    annual = trigger.dataset.unit === 'year';
    [selectedYear, selectedMonth] = trigger.dataset.period.split('-').map(Number);
    year = selectedYear;
    current.textContent = annual ? 'This year' : 'This month';
    current.href = targetFor(null);
    picker.showModal();
    if (annual) showYears();
    else {
      first = year;
      choosingYear = false;
      render();
      yearButton.focus();
    }
  }

  for (const trigger of document.querySelectorAll('[aria-controls="period-picker"]')) {
    trigger.addEventListener('click', () => openPicker(trigger));
  }
}

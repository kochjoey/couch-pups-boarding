// Browse years without navigating away from the selected cash flow report.
{
  const trigger = document.querySelector('[data-cash-date]');
  const picker = document.getElementById('cash-picker');
  const title = picker.querySelector('h2');
  const yearButton = picker.querySelector('[data-year]');
  const range = picker.querySelector('[data-years]');
  const back = picker.querySelector('[data-back]');
  const next = picker.querySelector('[data-next]');
  const grid = picker.querySelector('.cash-options');
  const annual = trigger.dataset.unit === 'year';
  const [selectedYear, selectedMonth] = trigger.dataset.cashDate.split('-').map(Number);
  const months = ['January','February','March','April','May','June','July','August','September','October','November','December'];
  // Match the date bounds used by the report.
  const min = 1900, max = 2200;
  let year, first, choosingYear;

  function select(year, month) {
    const target = new URL(location.href);
    target.searchParams.set('cash_date', year + '-' + String(month).padStart(2,'0'));
    target.hash = 'financial-summary';
    location.assign(target);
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

  back.addEventListener('click', () => move(-1));
  next.addEventListener('click', () => move(1));
  yearButton.addEventListener('click', showYears);
  trigger.addEventListener('click', () => {
    year = selectedYear;
    picker.showModal();
    if (annual) showYears();
    else {
      first = year;
      choosingYear = false;
      render();
      yearButton.focus();
    }
  });
}

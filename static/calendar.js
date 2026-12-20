(() => {
  const toggle = document.querySelector('.expand-month');
  const controls = [...document.querySelectorAll('.week-overflow')];
  const weeks = controls.map(row => row.closest('.week'));

  function syncToggle() {
    const expanded = weeks.every(week => !week.classList.contains('compact'));
    const label = expanded ? 'Collapse all' : 'Expand all';
    toggle.querySelector('span').textContent = label;
    toggle.title = label + ' weeks';
    toggle.setAttribute('aria-label', toggle.title);
    toggle.setAttribute('aria-expanded', expanded);
  }

  controls.forEach((row, index) => {
    const week = weeks[index];
    let opener = row.querySelector('.week-more');
    week.classList.add('compact');
    row.hidden = false;
    row.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button) return;
      const expanding = button.classList.contains('week-more');
      week.classList.toggle('compact', !expanding);
      if (expanding) {
        opener = button;
        week.querySelector('[data-overflow]').focus({preventScroll:true});
      } else {
        opener.focus({preventScroll:true});
        opener.scrollIntoView({block:'nearest'});
      }
      syncToggle();
    });
  });
  toggle.hidden = false;
  syncToggle();
  toggle.addEventListener('click', () => {
    const collapse = toggle.getAttribute('aria-expanded') === 'true';
    weeks.forEach(week => week.classList.toggle('compact', collapse));
    syncToggle();
  });
})();

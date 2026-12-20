// Enhance native fields only where the browser supports dismissible popovers.
if ('showPopover' in HTMLElement.prototype) {
  const pad = n => String(n).padStart(2, '0');
  const iso = d => [d.getFullYear(), pad(d.getMonth()+1), pad(d.getDate())].join('-');
  const dateOf = value => new Date(value + 'T12:00:00');
  const months = Array.from({length:12}, (_,m) => new Date(2000,m,1).toLocaleString('en-US',{month:'long'}));
  const clock = new Intl.DateTimeFormat('en-CA', {
    timeZone: document.body.dataset.zone || 'UTC', year:'numeric', month:'2-digit', day:'2-digit',
    hour:'2-digit', minute:'2-digit', hourCycle:'h23'
  });
  function now() {
    const parts = Object.fromEntries(clock.formatToParts(new Date()).map(p => [p.type,p.value]));
    return {date:parts.year+'-'+parts.month+'-'+parts.day, time:parts.hour+':'+parts.minute};
  }

  const monthNumbers = new Map([['sept',9]]);
  months.forEach((name, i) => {
    monthNumbers.set(name.toLowerCase(), i+1);
    monthNumbers.set(name.slice(0,3).toLowerCase(), i+1);
  });

  // Parse calendar components explicitly so invalid dates never roll into another month.
  function parseDate(value) {
    const text = value.trim().toLowerCase();
    if (!text || text.length > 80) return '';
    if (['today','yesterday','tomorrow'].includes(text)) {
      const d = dateOf(now().date);
      d.setDate(d.getDate() + ({today:0, yesterday:-1, tomorrow:1})[text]);
      return iso(d);
    }

    let parts;
    if (/^\d{6}(?:\d{2})?$/.test(text)) {
      // A contemporary four-digit year cannot also be a valid MMDD prefix.
      parts = /^(19|20|21)\d{6}$/.test(text)
        ? [text.slice(0,4),text.slice(4,6),text.slice(6)]
        : [text.slice(0,2),text.slice(2,4),text.slice(4)];
    } else {
      parts = text
        .replace(/^(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)[.,\s]+/, '')
        .replace(/(\d)(?:st|nd|rd|th)\b/, '$1')
        .split(/[\s,./\u2013\u2014-]+/);
    }
    if (parts.length !== 3) return '';
    let [a,b,year] = parts;
    const yearFirst = /^\d{4}$/.test(a);
    if (yearFirst) [year,a,b] = parts;
    if (!/^(?:\d{2}|\d{4})$/.test(year)) return '';
    if (year.length === 2) year = (Number(year) < 69 ? '20' : '19') + year;

    // Prefer month/day for ambiguous numbers. A named month is unambiguous.
    if (monthNumbers.has(b) || (!yearFirst && Number(a) > 12)) [a,b] = [b,a];
    const month = monthNumbers.get(a) || a;
    if (!/^\d{1,2}$/.test(month) || !/^\d{1,2}$/.test(b)) return '';
    const result = year+'-'+pad(month)+'-'+pad(b);
    return iso(dateOf(result)) === result ? result : '';
  }
  function parseTime(value) {
    const text = value.trim().toLowerCase();
    if (text.length > 32) return '';
    if (text === 'noon') return '12:00';
    if (text === 'midnight') return '00:00';
    const parts = text.match(/^(\d{1,2})(?:(?:\s*[:.]\s*|\s+)?([0-5]\d))?\s*(?:([ap])(?:\.?\s*m\.?)?)?$/);
    if (!parts) return '';
    let h = Number(parts[1]);
    if (parts[3]) {
      if (h < 1 || h > 12) return '';
      h = h%12 + (parts[3] === 'p' ? 12 : 0);
    }
    return h < 24 ? pad(h)+':'+(parts[2] || '00') : '';
  }
  function display(value) {
    if (value.includes(':')) {
      const [h,m] = value.split(':');
      return (h%12 || 12)+':'+m+(h >= 12 ? ' PM' : ' AM');
    }
    const [y,m,d] = value.split('-');
    return m+'/'+d+'/'+y;
  }

  function element(tag, parent, text, cls) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (cls) node.className = cls;
    parent.append(node);
    return node;
  }
  function button(parent, text, action, label) {
    const node = element('button',parent,text);
    node.type = 'button';
    if (label) node.setAttribute('aria-label',label);
    node.addEventListener('click', action);
    return node;
  }
  function select(parent,label,values,current,onchange) {
    const node = element('select',parent);
    node.setAttribute('aria-label',label);
    values.forEach(v => node.add(new Option(v,v,false,v===current)));
    node.onchange = () => onchange(node.value);
  }

  function calendar(panel, field, value, pick, multiple=false) {
    const today = now().date;
    const birth = field.name.endsWith('dob');
    const start = {end:'start',ends:'begins'}[field.name];
    const first = start && parseDate(field.form.elements[start]?.value || '');
    const overnight = field.name === 'end' && !!field.form.elements.service;
    function plus(date,n) {
      const d = dateOf(date);
      d.setDate(d.getDate()+n);
      return iso(d);
    }
    const min = first && overnight ? plus(first,1) : first;
    const base = value && (!min || value >= min) ? value : min || today;
    const cursor = dateOf(base);
    cursor.setDate(1);
    const bar = element('div',panel,'','picker-month');
    const grid = element('div',panel,'','picker-days');
    grid.addEventListener('keydown', e => {
      const delta = {ArrowLeft:-1, ArrowRight:1, ArrowUp:-7, ArrowDown:7}[e.key];
      if (!delta || !e.target.dataset.date) return;
      e.preventDefault();
      const next = plus(e.target.dataset.date,delta);
      if ((birth && next>today) || (min && next<min)) return;
      cursor.setTime(dateOf(next).getTime());
      cursor.setDate(1);
      render();
      grid.querySelector('[data-date="'+next+'"]').focus();
    });
    function move(delta) {
      cursor.setMonth(cursor.getMonth()+delta);
      render();
    }
    function render() {
      bar.replaceChildren();
      grid.replaceChildren();
      const y = cursor.getFullYear(), m = cursor.getMonth();
      button(bar,'‹',() => move(-1),'Previous month');
      select(bar,'Month',months,months[m],name => move(months.indexOf(name)-m));
      const years = Array.from({length:101}, (_,i) => y+(birth ? 0 : 20)-i);
      select(bar,'Year',years,y,year => {cursor.setFullYear(Number(year));render();});
      button(bar,'›',() => move(1),'Next month');
      for (const day of ['Su','Mo','Tu','We','Th','Fr','Sa']) element('b',grid,day);
      for (let i=0;i<cursor.getDay();i++) element('div',grid);
      const count = new Date(y,m+1,0).getDate();
      for (let day=1;day<=count;day++) {
        const date = iso(new Date(y,m,day));
        const node = button(grid, String(day), () => pick(date), months[m]+' '+day+', '+y);
        node.disabled = (birth && date>today) || !!(min && date<min);
        node.dataset.date = date;
        if (date === today) node.setAttribute('aria-current','date');
        if (!multiple && date === value) node.setAttribute('aria-pressed','true');
      }
      if (multiple) field.dispatchEvent(new Event('dates-rendered'));
    }
    render();
    if (multiple) return;
    const quick = element('div',panel,'','picker-quick');
    if (first && overnight) {
      for (const n of [1,2,7]) button(quick,n+(n===1?' night':' nights'),() => pick(plus(first,n)));
    } else {
      if (!min || min <= today) button(quick,'Today',() => pick(today));
      if (!birth && (!min || min <= plus(today,1))) button(quick,'Tomorrow',() => pick(plus(today,1)));
      if (min) button(quick,'Same day',() => pick(first));
    }
  }

  function times(panel, field, value, pick) {
    const {earliest,latest} = field.dataset;
    const quick = element('div',panel,'','picker-quick');
    button(quick,'Now',() => pick(now().time));
    for (const time of new Set([earliest,latest])) {
      if (time) button(quick,display(time),() => pick(time));
    }
    const list = element('div',panel,'','picker-times');
    let selected;
    const anchor = value || earliest || '08:00';
    for (let n=0;n<1440;n+=15) {
      const time = pad(Math.floor(n/60))+':'+pad(n%60);
      const node = button(list,display(time),() => pick(time));
      if (time === value) node.setAttribute('aria-pressed','true');
      if (time <= anchor) selected = node;
    }
    list.scrollTop = selected.offsetTop - selected.offsetHeight - 3;
    element('p',panel,'Type 230pm or 1430 for 2:30 PM.');
  }

  function enhance(field) {
    const time = field.getAttribute('type') === 'time';
    function parse(value) {
      if (!time) return parseDate(value);
      const result = parseTime(value);
      // A bare hour can mean the afternoon when only PM fits pickup hours.
      // Explicit AM/PM and 24-hour times are always respected.
      if (['departure', 'pickup'].includes(field.name) && /^([1-9]|1[01])$/.test(value)) {
        const {earliest, latest} = field.dataset;
        const pm = (Number(value) + 12) + ':00';
        if (result < earliest && pm >= earliest && pm <= latest) return pm;
      }
      return result;
    }
    const wrapper = document.createElement('div');
    wrapper.className = 'picker-field' + (time ? ' picker-time' : '');
    field.before(wrapper);
    wrapper.append(field);
    field.type = 'text';
    field.placeholder = time ? '9:00 AM' : 'MM/DD/YYYY';
    field.autocomplete = 'off';
    const title = (field.labels[0]?.textContent || (time?'Time':'Date')).replace(/:$/, '');
    const trigger = button(wrapper,'',open,'Choose '+title.toLowerCase());
    trigger.innerHTML = '<svg class="icon" aria-hidden="true"><use href="/icons.svg#'+(time?'clock-3':'calendar-days')+'"></use></svg>';
    const panel = element('div', field.closest('[data-record-view]') || document.body, '', 'picker');
    panel.popover = 'auto';
    panel.id = field.id+'-picker';
    panel.setAttribute('role','dialog');
    panel.setAttribute('aria-label',title);
    trigger.setAttribute('aria-controls',panel.id);
    trigger.setAttribute('aria-haspopup','dialog');
    panel.addEventListener('toggle', e => trigger.setAttribute('aria-expanded',e.newState==='open'));
    function update(format) {
      const raw = field.value.trim();
      const valid = parse(raw);
      field.dataset.iso = valid;
      field.setCustomValidity(raw && !valid ? (time?'Enter a time like 9:30 AM or 14:30.':'Enter a valid date, such as April 4, 2025 or 04/04/2025.') : '');
      if (format && valid) field.value = display(valid);
    }
    function pick(value) {
      field.value = value ? display(value) : '';
      field.dispatchEvent(new Event('input',{bubbles:true}));
      field.dispatchEvent(new Event('change',{bubbles:true}));
      panel.hidePopover();
      trigger.focus({preventScroll:true});
    }
    function open() {
      panel.replaceChildren();
      const header = element('div',panel,'','picker-header');
      element('strong',header,title);
      if (!field.required) button(header,'Clear',() => pick(''));
      button(header,'×',() => panel.hidePopover(),'Close');
      panel.showPopover();
      (time ? times : calendar)(panel,field,parse(field.value.trim()),pick);
      const rect = wrapper.getBoundingClientRect();
      const below = rect.bottom+6;
      panel.style.left = Math.max(8,Math.min(rect.left,innerWidth-panel.offsetWidth-10))+'px';
      panel.style.top = Math.max(8,below+panel.offsetHeight<innerHeight-8 ? below :
        Math.min(innerHeight-panel.offsetHeight-8,rect.top-panel.offsetHeight-6))+'px';
      const focus = panel.querySelector('[aria-pressed]:enabled') ||
        panel.querySelector('[aria-current]:enabled') || panel.querySelector('.picker-days button:enabled') ||
        panel.querySelector('button');
      focus.focus({preventScroll:true});
    }
    field.addEventListener('input', e => {
      // Leave room for an AM/PM suffix and avoid moving the caret during edits.
      const complete = time && !e.isComposing && e.inputType === 'insertText' &&
        field.selectionStart === field.value.length &&
        /(?:[ap]m$|^(?:00|1[3-9]|2[0-3]):?\d{2}$)/i.test(field.value);
      update(e.inputType === 'insertFromPaste' || complete);
    });
    field.addEventListener('blur', () => update(true));
    field.addEventListener('keydown', e => {
      if (e.key==='ArrowDown') {e.preventDefault();open();}
    });
    field.form.addEventListener('formdata', e => {
      if (!field.disabled && field.name && e.formData.has(field.name))
        e.formData.set(field.name,parse(field.value.trim()));
    });
    update(true);
  }

  function enhanceDates(root) {
    root.querySelectorAll('input[type=date],input[type=time]').forEach(enhance);
  }
  enhanceDates(document);
  document.addEventListener('record-opened', event => enhanceDates(event.target));

  function daycareDates(root) {
    const input = root.querySelector('input');
    const start = input.form.elements.start;
    const service = input.form.elements.service;
    const details = root.querySelector('details');
    const panel = root.querySelector('.visit-picker');
    const clear = root.querySelector('[data-clear-days]');
    const list = root.querySelector('[data-day-list]');
    const extras = new Set(input.value.split(',').filter(Boolean));
    // Leave malformed values visible for manual correction.
    if ([...extras].some(v => !parseDate(v) || parseDate(v) !== v)) return;
    root.querySelector('.date-fallback').hidden = true;
    details.hidden = false;
    const label = date => dateOf(date).toLocaleDateString('en-US', {
      weekday:'short', month:'short', day:'numeric', year:'numeric'
    });
    function update() {
      const first = start.dataset.iso;
      extras.delete(first);
      const dates = [...extras].sort();
      if (input.value !== dates.join(',')) {
        input.value = dates.join(',');
        input.dispatchEvent(new Event('input'));
      }
      const count = dates.length + (first ? 1 : 0);

      root.querySelector('[data-day-count]').textContent = count + (count === 1 ? ' day' : ' days');
      details.querySelector('summary').textContent = dates.length ?
        count + ' daycare days · Edit dates' : '+ Add more daycare dates';
      clear.hidden = !dates.length;
      list.replaceChildren();
      if (first) element('span',list,label(first) + ' · Check-in date');
      dates.forEach(date => button(list,label(date)+' ×',() => toggle(date),'Remove '+label(date)));
      for (const node of panel.querySelectorAll('[data-date]')) {
        const date = node.dataset.date;
        node.disabled = date === first || (extras.size >= 99 && !extras.has(date));
        if (date === first || extras.has(date)) node.setAttribute('aria-pressed','true');
        else node.removeAttribute('aria-pressed');
      }
      for (const save of input.form.querySelectorAll('[data-save]')) {
        save.textContent = service.value === 'Daycare' && count > 1 ? 'Save '+count+' bookings' : 'Save';
      }
    }
    function toggle(date) {
      if (!start.dataset.iso) {
        start.value = display(date);
        start.dispatchEvent(new Event('input'));
      } else if (extras.has(date)) extras.delete(date);
      else extras.add(date);
      update();
    }
    function renderCalendar() {
      panel.replaceChildren();
      calendar(panel,start,start.dataset.iso,toggle,true);
    }
    clear.addEventListener('click', () => {extras.clear();update();});
    start.addEventListener('dates-rendered',update);
    start.addEventListener('input', update);
    start.addEventListener('change', renderCalendar);
    details.addEventListener('toggle', () => {if (details.open) renderCalendar();});
    service.addEventListener('change',update);
    renderCalendar();
  }
  const moreDates = document.querySelector('#daycare-dates');
  if (moreDates) daycareDates(moreDates);
  document.addEventListener('fee-added',event => enhanceDates(event.target));
}

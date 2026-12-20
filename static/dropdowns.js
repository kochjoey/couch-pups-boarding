// Keep the select as the form's source of truth, including validation and no-script use.
if ('showPopover' in HTMLElement.prototype) {
  const controls = new WeakMap();
  let serial = 0;

  function enhance(field) {
    if (controls.has(field) || field.multiple || field.size > 1) return;
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'choice-trigger';
    for (const name of ['care-style', 'period-select']) {
      if (field.classList.contains(name)) trigger.classList.add(name);
    }
    trigger.innerHTML = '<span></span><svg class="icon" aria-hidden="true"><use href="/icons.svg#chevron-right"></use></svg>';
    const text = trigger.firstElementChild;
    const panel = document.createElement('div');
    panel.className = 'choice-menu';
    panel.id = 'choice-menu-' + ++serial;
    panel.popover = 'auto';
    panel.setAttribute('role', 'menu');
    const label = field.getAttribute('aria-label') || field.labels[0]?.textContent.trim() || field.name;
    panel.setAttribute('aria-label', label);
    trigger.setAttribute('aria-haspopup', 'menu');
    trigger.setAttribute('aria-expanded', 'false');
    trigger.setAttribute('aria-controls', panel.id);
    trigger.setAttribute('popovertarget', panel.id);
    // Keep the select adjacent to any conditional custom payment input.
    field.before(trigger, panel);
    field.tabIndex = -1;
    field.classList.add('choice-source');
    field.setAttribute('aria-hidden', 'true');
    field.addEventListener('focus', () => trigger.focus());
    function sync() {
      const title = field.selectedOptions[0]?.label || 'Select…';
      text.textContent = title;
      trigger.disabled = field.disabled;
      trigger.hidden = field.hidden;
      trigger.setAttribute('aria-label', label + ', ' + title);
      for (const attr of ['aria-invalid', 'aria-describedby']) {
        if (field.hasAttribute(attr)) trigger.setAttribute(attr, field.getAttribute(attr));
        else trigger.removeAttribute(attr);
      }
    }
    controls.set(field, sync);
    sync();
    field.addEventListener('change', sync);
    if (document.activeElement === field) trigger.focus({preventScroll:true});

    let choices, prefix, lastKey;
    function move(item) {
      if (!item) return;
      item.focus({preventScroll:true});
      const y = item.offsetTop;
      if (y < panel.scrollTop) panel.scrollTop = y - 5;
      else if (y + item.offsetHeight > panel.scrollTop + panel.clientHeight)
        panel.scrollTop = y + item.offsetHeight - panel.clientHeight + 5;
    }
    function open() {
      // Build on demand so dependent menus and newly inserted choices are current.
      const items = document.createDocumentFragment();
      for (const option of field.options) {
        if (option.hidden || option.parentElement.hidden) continue;
        const item = document.createElement('button');
        item.type = 'button';
        item.tabIndex = -1;
        item.setAttribute('role', 'menuitemradio');
        item.setAttribute('aria-checked', option.selected);
        item.disabled = option.matches(':disabled');
        item.dataset.index = option.index;
        item.textContent = option.label;
        items.append(item);
      }
      panel.replaceChildren(items);
      choices = Array.from(panel.querySelectorAll('button:enabled'));
      prefix = '';
      lastKey = 0;
      panel.showPopover();
      const rect = trigger.getBoundingClientRect();
      const below = innerHeight - rect.bottom - 13;
      const above = rect.top - 13;
      panel.style.minWidth = Math.min(rect.width, innerWidth - 16) + 'px';
      panel.style.maxHeight = Math.max(64, Math.min(320, Math.max(above, below))) + 'px';
      const top = below >= panel.offsetHeight ? rect.bottom + 5 : rect.top - panel.offsetHeight - 5;
      const left = field.classList.contains('care-style') ? rect.right - panel.offsetWidth : rect.left;
      panel.style.top = Math.max(8, top) + 'px';
      panel.style.left = Math.max(8, Math.min(left, innerWidth - panel.offsetWidth - 8)) + 'px';
      const current = choices.find(item => item.getAttribute('aria-checked') === 'true') || choices[0];
      if (current) panel.scrollTop = current.offsetTop - (panel.clientHeight - current.offsetHeight) / 2;
      move(current);
    }
    trigger.addEventListener('click', event => {
      event.preventDefault();
      if (panel.matches(':popover-open')) panel.hidePopover();
      else open();
    });
    trigger.addEventListener('keydown', event => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        open();
      }
    });
    panel.addEventListener('beforetoggle', event => {
      trigger.setAttribute('aria-expanded', event.newState === 'open');
    });
    panel.addEventListener('click', event => {
      const item = event.target.closest('button');
      if (!item || item.disabled) return;
      panel.hidePopover();
      trigger.focus({preventScroll:true});
      const index = Number(item.dataset.index);
      if (index === field.selectedIndex) return;
      const calendar = trigger.closest('.picker-month');
      const calendarIndex = calendar && Array.from(calendar.querySelectorAll('.choice-trigger')).indexOf(trigger);
      field.selectedIndex = index;
      field.dispatchEvent(new Event('input', {bubbles:true}));
      field.dispatchEvent(new Event('change', {bubbles:true}));
      // A date picker rebuilds its month and year fields when either changes.
      if (!trigger.isConnected && calendar?.isConnected) {
        calendar.querySelectorAll('.choice-trigger')[calendarIndex]?.focus({preventScroll:true});
      }
    });
    panel.addEventListener('keydown', event => {
      const i = choices.indexOf(event.target);
      const last = choices.length - 1;
      const next = {ArrowDown:i === last ? 0 : i+1, ArrowUp:i === 0 ? last : i-1, Home:0, End:last};
      if (event.key === 'Tab') {
        panel.hidePopover();
        trigger.focus({preventScroll:true});
      } else if (Object.hasOwn(next, event.key)) {
        event.preventDefault();
        move(choices[next[event.key]]);
      } else if (event.key.length === 1 && event.key !== ' ' && !event.ctrlKey && !event.metaKey && !event.altKey) {
        event.preventDefault();
        prefix = (event.timeStamp - lastKey < 800 ? prefix : '') + event.key.toLowerCase();
        lastKey = event.timeStamp;
        move(choices.find(item => item.textContent.toLowerCase().startsWith(prefix)));
      }
    });
  }

  function scan(root) {
    if (root.matches('select')) enhance(root);
    else root.querySelectorAll('select').forEach(enhance);
  }
  function refresh(root) {
    root.querySelectorAll('select').forEach(field => controls.get(field)?.());
  }
  // Record dialogs, fee rows, calendars and range filters replace fields in place.
  scan(document.body);
  new MutationObserver(records => {
    const changed = new Set();
    for (const record of records) {
      const field = record.target.closest('select');
      if (field) changed.add(field);
      else for (const node of record.addedNodes) {
        if (node.nodeType === 1 && node.isConnected && !node.closest('.choice-menu')) scan(node);
      }
    }
    changed.forEach(field => controls.get(field)?.());
  }).observe(document.body, {childList:true, subtree:true, attributeFilter:['disabled','hidden','selected','aria-invalid','aria-describedby']});
  window.addEventListener('pageshow', () => refresh(document));
  document.addEventListener('reset', event => queueMicrotask(() => refresh(event.target)));
  function dismiss(event) {
    const panel = document.querySelector('.choice-menu:popover-open');
    if (panel && event.target !== panel) panel.hidePopover();
  }
  window.addEventListener('resize', dismiss);
  document.addEventListener('scroll', dismiss, true);
}

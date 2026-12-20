// Keep unsaved edits in the other settings forms intact.
const appearance = document.getElementById('appearance');
const themeSheet = document.getElementById('dark-theme');
const themeMedia = {light:'not all', dark:'screen', system:'screen and (prefers-color-scheme: dark)'};
appearance.addEventListener('submit', async event => {
  event.preventDefault();
  if (appearance.hasAttribute('aria-busy')) return;
  const button = event.submitter;
  const status = appearance.querySelector('[role=status]');
  status.textContent = '';
  appearance.setAttribute('aria-busy', 'true');
  try {
    const response = await fetch(appearance.action, {
      method:'POST', body:new FormData(appearance, button), headers:{Accept:'application/json'}
    });
    if (!response.ok || (await response.json()).theme !== button.value) throw new Error();
    themeSheet.media = themeMedia[button.value];
    for (const option of appearance.querySelectorAll('button')) {
      option.setAttribute('aria-pressed', option === button);
    }
    status.textContent = button.textContent.trim() + ' appearance saved.';
  } catch {
    status.textContent = 'Could not confirm the change. Refresh and try again.';
  } finally {
    appearance.removeAttribute('aria-busy');
  }
});

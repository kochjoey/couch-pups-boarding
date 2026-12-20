(() => {
  const status = document.querySelector('p[role=status]');
  let tries = 0;
  async function check() {
    try {
      const result = await fetch('/maintenance/', {cache:'no-store', signal:AbortSignal.timeout(8000)});
      if (result.ok) {
        const doc = new DOMParser().parseFromString(await result.text(), 'text/html');
        if (!doc.querySelector('script[src^="/maintenance.js"]')) {
          location.replace(result.url);
          return;
        }
      }
    } catch {
      // The service is briefly offline during an update.
    }
    if (++tries < 60) setTimeout(check, 2500);
    else status.prepend('Still waiting for the server. ');
  }
  setTimeout(check, 2000);
})();

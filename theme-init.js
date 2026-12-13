try {
  const mode = localStorage.getItem('remna-theme') || 'dark';
  document.documentElement.dataset.theme = mode === 'system'
    ? (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
    : (['dark', 'light', 'night'].includes(mode) ? mode : 'dark');
} catch {}

const selectControls = new WeakMap();
let activeSelect = null;
let selectMenuId = 0;

function syncSelect(select) {
  selectControls.get(select)?.();
}

function enhanceSelect(select) {
  if (select.multiple || select.size > 1 || typeof HTMLElement.prototype.showPopover !== 'function') return;
  const label = select.labels?.[0];
  const name = select.getAttribute('aria-label') || [...(label?.childNodes || [])]
    .filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent.trim()).filter(Boolean).join(' ');
  const control = document.createElement('span');
  control.className = 'select-ui';
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'select-trigger';
  button.setAttribute('role', 'combobox');
  button.setAttribute('aria-haspopup', 'listbox');
  button.setAttribute('aria-expanded', 'false');
  if (name) button.setAttribute('aria-label', name);
  const caption = document.createElement('span');
  button.append(caption);
  const menu = document.createElement('div');
  menu.id = `select-menu-${++selectMenuId}`;
  caption.id = `${menu.id}-value`;
  button.setAttribute('aria-describedby', caption.id);
  menu.className = 'select-menu';
  menu.setAttribute('popover', 'manual');
  menu.setAttribute('role', 'listbox');
  if (name) menu.setAttribute('aria-label', name);
  button.setAttribute('aria-controls', menu.id);
  select.before(control);
  control.append(select, button, menu);
  select.tabIndex = -1;
  select.classList.add('select-source');
  select.setAttribute('aria-hidden', 'true');
  label?.classList.add('select-enhanced');

  let entries = [];
  let current = -1;
  let search = '';
  let searchAt = 0;
  const isOpen = () => menu.matches(':popover-open');
  function close() {
    if (isOpen()) menu.hidePopover();
    button.setAttribute('aria-expanded', 'false');
    button.removeAttribute('aria-activedescendant');
    if (activeSelect?.menu === menu) activeSelect = null;
  }

  function place() {
    const rect = button.getBoundingClientRect();
    if (rect.height === 0 || rect.bottom < 0 || rect.top > innerHeight) {
      close();
      return;
    }
    const width = Math.min(innerWidth - 16, Math.max(rect.width, 184));
    const below = innerHeight - rect.bottom - 12;
    const above = rect.top - 12;
    menu.style.width = `${width}px`;
    const height = Math.min(menu.scrollHeight, 300);
    const upward = below < height && above > below;
    menu.style.maxHeight = `${Math.max(46, Math.min(300, upward ? above : below))}px`;
    menu.style.left = `${Math.max(8, Math.min(rect.left, innerWidth - width - 8))}px`;
    menu.style.top = `${upward ? rect.top - menu.offsetHeight - 5 : rect.bottom + 5}px`;
    menu.classList.toggle('opens-up', upward);
  }

  function move(index) {
    if (index < 0 || !entries[index]) return;
    entries[current]?.row.classList.remove('active');
    current = index;
    const row = entries[index].row;
    row.classList.add('active');
    button.setAttribute('aria-activedescendant', row.id);
    row.scrollIntoView({block: 'nearest', inline: 'nearest'});
  }

  function build() {
    const options = [...select.options];
    entries = options.flatMap((option, index) => {
      if (option.hidden || option.parentElement.hidden) return [];
      const row = document.createElement('div');
      row.id = `${menu.id}-${index}`;
      row.className = 'select-menu-option';
      row.dataset.optionIndex = String(index);
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', String(option.selected));
      const disabled = option.disabled || option.parentElement.disabled;
      if (disabled) row.setAttribute('aria-disabled', 'true');
      row.textContent = option.label;
      return [{option, index, row, disabled}];
    });
    menu.replaceChildren(...entries.map(entry => entry.row));
    current = -1;
  }

  function open(direction = 1) {
    if (button.disabled || isOpen()) return;
    activeSelect?.close();
    build();
    const selected = entries.findIndex(entry => entry.option.selected && !entry.disabled);
    const first = direction < 0 ? entries.findLastIndex(entry => !entry.disabled) : entries.findIndex(entry => !entry.disabled);
    if (first < 0) return;
    menu.showPopover();
    activeSelect = {button, menu, close, place};
    button.setAttribute('aria-expanded', 'true');
    place();
    move(selected < 0 ? first : selected);
  }

  function choose(entry) {
    if (!entry || entry.disabled) return;
    close();
    button.focus({preventScroll: true});
    if (select.selectedIndex === entry.index) return;
    select.selectedIndex = entry.index;
    sync();
    select.dispatchEvent(new Event('input', {bubbles: true}));
    select.dispatchEvent(new Event('change', {bubbles: true}));
  }

  function sync() {
    caption.textContent = select.selectedOptions[0]?.label || '';
    button.disabled = select.matches(':disabled');
    if (button.disabled) close();
  }

  button.addEventListener('click', event => {
    event.preventDefault();
    if (isOpen()) close();
    else open();
  });
  button.addEventListener('keydown', event => {
    const key = event.key;
    if (key === 'Tab') {
      close();
      return;
    }
    if (key === 'Escape' && isOpen()) {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    const direction = key === 'ArrowUp' || key === 'End' ? -1 : 1;
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(key)) {
      event.preventDefault();
      if (!isOpen()) open(direction);
      else if (key === 'Home') move(entries.findIndex(entry => !entry.disabled));
      else if (key === 'End') move(entries.findLastIndex(entry => !entry.disabled));
      else {
        let next = current + direction;
        while (entries[next]?.disabled) next += direction;
        move(next);
      }
    } else if ((key === 'Enter' || key === ' ') && isOpen()) {
      event.preventDefault();
      choose(entries[current]);
    } else if (key.length === 1 && key !== ' ' && !event.ctrlKey && !event.altKey && !event.metaKey) {
      event.preventDefault();
      if (!isOpen()) open();
      const now = performance.now();
      search = (now - searchAt > 650 ? '' : search) + key.toLocaleLowerCase();
      searchAt = now;
      move(entries.findIndex(entry => !entry.disabled && entry.option.label.toLocaleLowerCase().startsWith(search)));
    }
  });
  menu.addEventListener('mousedown', event => event.preventDefault());
  menu.addEventListener('click', event => {
    event.preventDefault();
    const row = event.target.closest('[data-option-index]');
    if (row) choose(entries.find(entry => entry.row === row));
  });
  select.addEventListener('change', sync);
  select.addEventListener('focus', () => button.focus({preventScroll: true}));
  select.form?.addEventListener('reset', () => requestAnimationFrame(sync));
  new MutationObserver(() => {
    sync();
    if (!isOpen()) return;
    build();
    place();
    const selected = entries.findIndex(entry => entry.option.selected && !entry.disabled);
    move(selected < 0 ? entries.findIndex(entry => !entry.disabled) : selected);
  }).observe(select, {subtree: true, childList: true, characterData: true, attributes: true});
  selectControls.set(select, sync);
  sync();
}

document.addEventListener('pointerdown', event => {
  if (activeSelect && !activeSelect.menu.contains(event.target) && !activeSelect.button.contains(event.target)) activeSelect.close();
});
document.addEventListener('scroll', event => {
  if (activeSelect && event.target !== activeSelect.menu) activeSelect.place();
}, {capture: true, passive: true});
window.addEventListener('resize', () => activeSelect?.place());
document.addEventListener('close', event => {
  if (activeSelect && event.target.contains(activeSelect.button)) activeSelect.close();
}, true);
document.addEventListener('DOMContentLoaded', () => document.querySelectorAll('select').forEach(enhanceSelect));

// Karta „Raport krwiodawcy”: PDF i kopia CSV do otwarcia, udostępnienia, wysłania e-mailem albo zapisania.
const TEXTS = {
  pl: {
    card: 'Raport krwiodawcy', about: 'Raport PDF i kopia CSV donacji: otwórz, udostępnij, wyślij lub zapisz.',
    pdf: 'Raport PDF', csv: 'Kopia CSV', share: '📤 Otwórz lub udostępnij', mail: '✉️ Wyślij e-mailem', save: '💾 Tylko zapisz', close: 'Zamknij',
    wait: 'Przygotowuję…', saved: 'Plik jest w folderze Pobrane.', sending: 'Wysyłam…', sent: 'Wysłano raport PDF i kopię CSV na adres z ustawień.',
    open: 'Plik zapisany w folderze Pobrane. Dotknij go, żeby otworzyć, albo przytrzymaj i wybierz Udostępnij.',
    mailfail: 'Nie udało się wysłać.', fail: 'Nie udało się przygotować pliku. Spróbuj ponownie.', none: 'Nie ma takiego dawcy. Wybierz encję dawcy w ustawieniach karty.',
  },
  en: {
    card: 'Blood donor report', about: 'PDF report and CSV copy of donations: open, share, send or save.',
    pdf: 'PDF report', csv: 'CSV copy', share: '📤 Open or share', mail: '✉️ Send by e-mail', save: '💾 Save only', close: 'Close',
    wait: 'Preparing…', saved: 'The file is in Downloads.', sending: 'Sending…', sent: 'The PDF report and CSV copy were sent to the address from the settings.',
    open: 'Saved in Downloads. Tap the file to open it, or press and hold it and choose Share.',
    mailfail: 'Sending failed.', fail: 'The file could not be prepared. Try again.', none: 'No such donor. Choose a donor entity in the card settings.',
  },
};
const TYPES = { pdf: 'application/pdf', csv: 'text/csv' };
const texts = (hass) => TEXTS[(hass?.language || 'pl').startsWith('pl') ? 'pl' : 'en'];
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const androidApp = () => !!(window.externalApp || window.externalAppV2) && /Android/i.test(navigator.userAgent);

const save = (url) => {
  const a = document.createElement('a');
  a.href = url; a.target = '_blank'; a.rel = 'noopener'; a.download = ''; a.style.display = 'none';
  document.body.appendChild(a); a.click(); a.remove();
};
const canShare = (file) => {
  try { return !!navigator.canShare && navigator.canShare({ files: [file] }); } catch { return false; }
};

// Dawca z wybranej encji, a bez niej pierwszy znaleziony: { wpis, przycisk wysyłania e-mailem }
const findDonor = (hass, entity) => {
  const entry = (id) => hass.devices[hass.entities[id]?.device_id]?.config_entries[0];
  const mails = Object.values(hass.entities).filter((e) => e.platform === 'krwiodawca' && e.translation_key === 'email_report');
  const mail = entity ? mails.find((e) => entry(e.entity_id) === entry(entity)) : mails[0];
  return mail && entry(mail.entity_id) ? { entry: entry(mail.entity_id), mail: mail.entity_id } : null;
};

const STYLE = `
  .back{position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.45);display:flex;align-items:flex-end;justify-content:center}
  .sheet{box-sizing:border-box;width:100%;max-width:460px;padding:18px 16px calc(18px + env(safe-area-inset-bottom));border-radius:28px 28px 0 0;
    background:var(--card-background-color,#fff);color:var(--primary-text-color,#212121);font-family:var(--ha-font-family-body,Roboto,sans-serif)}
  h2{margin:0 8px 12px;font-size:18px;font-weight:600}
  button{display:block;width:100%;min-height:52px;margin:8px 0;padding:0 20px;border:0;border-radius:26px;font-size:15px;font-weight:600;
    font-family:inherit;text-align:left;color:inherit;background:var(--secondary-background-color,#eee);cursor:pointer}
  button:disabled{opacity:.5}
  .close{text-align:center;background:none;color:var(--secondary-text-color,#666)}
  p{min-height:20px;margin:6px 8px 0;font-size:14px;color:var(--secondary-text-color,#666)}`;

// Treści trafiają do strony tylko przez textContent, więc nic z zewnątrz nie zamieni się w kod.
const make = (tag, text, name) => {
  const el = document.createElement(tag);
  if (text) el.textContent = text;
  if (name) el.className = name;
  return el;
};

const showSheet = async (hass, donor, kind) => {
  const t = texts(hass);
  const box = make('div');
  const root = box.attachShadow({ mode: 'open' });
  const back = make('div', '', 'back');
  const sheet = make('div', '', 'sheet');
  const [share, mail, keep, close] = ['share', 'mail', 'save', 'close'].map((key) => make('button', t[key], key));
  const note = make('p', t.wait);
  const say = (text) => { note.textContent = text; };
  const hide = () => { box.remove(); window.removeEventListener('keydown', escape); };
  const escape = (ev) => { if (ev.key === 'Escape') hide(); };
  sheet.setAttribute('role', 'dialog');
  sheet.setAttribute('aria-modal', 'true');
  sheet.append(make('h2', t[kind]), share, mail, keep, note, close);
  back.append(sheet);
  root.append(make('style', STYLE), back);
  document.body.append(box);
  window.addEventListener('keydown', escape);
  close.onclick = hide;
  back.onclick = (ev) => { if (ev.target === back) hide(); };
  share.disabled = keep.disabled = true;

  mail.onclick = async () => {
    mail.disabled = true;
    say(t.sending);
    try {
      await hass.callService('button', 'press', { entity_id: donor.mail }, undefined, false);
      say(t.sent);
    } catch (err) {
      say((err?.message || t.mailfail).replace(/^Validation error:\s*/, ''));
      mail.disabled = false;
    }
  };

  try {
    const { path } = await hass.callWS({ type: 'auth/sign_path', path: `/api/krwiodawca/${donor.entry}/donacje.${kind}`, expires: 900 });
    const url = new URL(path, location.origin).href;
    keep.onclick = () => { save(url); say(t.saved); };
    if (canShare(new File(['x'], `x.${kind}`, { type: TYPES[kind] }))) {
      const reply = await fetch(url);
      if (!reply.ok) throw new Error(reply.status);
      const name = /filename="([^"]+)"/.exec(reply.headers.get('content-disposition') || '')?.[1] || `donacje.${kind}`;
      const file = new File([await reply.blob()], name, { type: TYPES[kind] });
      share.onclick = () => navigator.share({ files: [file], title: name }).then(hide, () => {});
    } else {
      share.onclick = async () => {
        share.disabled = true;
        save(url);
        say(t.open);
        if (androidApp()) { // aplikacja na Androida nie umie udostępnić pliku, ale otworzy systemowe Pobrane
          await wait(3500);
          location.href = 'intent:#Intent;action=android.intent.action.VIEW_DOWNLOADS;end';
        }
        share.disabled = false;
      };
    }
    share.disabled = keep.disabled = false;
    if (note.textContent === t.wait) say('');
  } catch {
    say(t.fail);
  }
};

class KrwiodawcaRaportCard extends HTMLElement {
  static getStubConfig(hass) {
    const donor = hass && findDonor(hass);
    return donor ? { entity: donor.mail } : {};
  }

  static getConfigForm() {
    return { schema: [{ name: 'entity', selector: { entity: { filter: { integration: 'krwiodawca', domain: 'button' } } } }] };
  }

  setConfig(config) {
    if (config.entity !== undefined && typeof config.entity !== 'string') throw new Error('entity');
    this._config = config;
    this._key = null;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  getCardSize() { return 1; }

  getGridOptions() { return { columns: 12, rows: 'auto', min_columns: 6 }; }

  _render() {
    if (!this._hass || !this._config) return;
    const donor = findDonor(this._hass, this._config.entity);
    const key = `${donor?.entry}|${this._hass.language}`;
    if (key === this._key) return;
    this._key = key;
    const t = texts(this._hass);
    const card = make('ha-card');
    const row = make('div', '', 'row');
    for (const kind of donor ? ['pdf', 'csv'] : []) {
      const button = make('button');
      const icon = make('ha-icon');
      icon.setAttribute('icon', kind === 'pdf' ? 'mdi:file-pdf-box' : 'mdi:file-delimited');
      button.append(icon, make('span', t[kind]));
      button.onclick = () => showSheet(this._hass, findDonor(this._hass, this._config.entity) || donor, kind);
      row.append(button);
    }
    if (!donor) row.append(make('p', t.none));
    const style = make('style', `.row{display:flex;gap:8px;padding:12px}
      button{flex:1;display:flex;align-items:center;gap:12px;min-height:48px;padding:0 16px;border:0;border-radius:24px;font:inherit;font-weight:600;
        color:var(--primary-text-color);background:var(--secondary-background-color);cursor:pointer}
      ha-icon{color:var(--state-icon-color)} p{margin:0}`);
    card.append(row);
    (this.shadowRoot || this.attachShadow({ mode: 'open' })).replaceChildren(style, card);
  }
}

if (!customElements.get('krwiodawca-raport-card')) {
  customElements.define('krwiodawca-raport-card', KrwiodawcaRaportCard);
  const t = texts({ language: document.querySelector('home-assistant')?.hass?.language || document.documentElement.lang || 'pl' });
  (window.customCards ||= []).push({ type: 'krwiodawca-raport-card', name: t.card, description: t.about, documentationURL: 'https://github.com/BastianSoze/krwiodawca' });
}

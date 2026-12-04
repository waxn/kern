<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // Everyone you've been in touch with (mail/contacts.py), with their history and pictures.
  import { onMount } from 'svelte';
  import { api } from '../api.svelte.js';
  import { errorToast, toast, ui } from '../state.svelte.js';
  import { navigate } from '../router.svelte.js';
  import { openCompose } from '../compose.svelte.js';
  import { shortDate } from '../format.js';
  import { contactsUi, loadPhotos, squarePicture } from '../photos.svelte.js';
  import Avatar from '../components/Avatar.svelte';
  import Icon from '../components/Icon.svelte';

  const TABS = [
    ['contacts', 'Contacts'], ['frequent', 'Frequent'], ['other', 'Other contacts'],
    ['starred', 'Starred'], ['hidden', 'Removed'],
  ];
  const EMPTY = {
    contacts: 'People you write to show up here. You can also add someone yourself.',
    frequent: 'The people you write to most will show up here.',
    other: 'Nobody has written to you without a reply yet.',
    starred: 'Star a contact to keep them at hand.',
    hidden: 'Nobody has been removed.',
  };
  const SOURCE = { upload: 'your upload', email: 'from their email', gravatar: 'from Gravatar', site: 'their website’s icon' };

  let view = $state('contacts');
  let q = $state('');
  let rows = $state([]);
  let total = $state(0);
  let counts = $state({});
  let loading = $state(true);
  let person = $state(null);
  let name = $state('');
  let notes = $state('');
  let adding = $state(false);
  let draft = $state({ address: '', name: '' });
  let addError = $state('');
  let asked = 0;
  let timer;

  async function load(more = false) {
    const mine = ++asked;
    try {
      const r = await api.get('/contacts/list', { view, q: q.trim(), offset: more ? rows.length : 0 });
      if (mine !== asked) return;
      rows = more ? [...rows, ...r.contacts] : r.contacts;
      total = r.total;
      counts = r.counts;
    } catch (e) {
      errorToast(e);
    } finally {
      if (mine === asked) loading = false;
    }
  }
  function pickView(v) {
    view = v;
    rows = [];
    loading = true;
    load();
  }
  function searchSoon() {
    clearTimeout(timer);
    timer = setTimeout(() => load(), 200);
  }
  function show(c) {
    person = c;
    name = c.customName;
    notes = c.notes;
  }
  async function open(id) {
    try {
      show(await api.get(`/contacts/${id}`));
    } catch (e) {
      errorToast(e);
    }
  }
  async function change(changes, message) {
    try {
      const updated = await api.patch(`/contacts/${person.id}`, changes);
      // Starring must not throw away what you are typing, including while the request was out.
      const typed = { name, notes };
      show(updated);
      if (!('name' in changes)) ({ name, notes } = typed);
      if (message) toast(message);
      load();
    } catch (e) {
      errorToast(e);
    }
  }
  async function remove() {
    const gone = person;
    try {
      await api.del(`/contacts/${gone.id}`);
      person = null;
      toast(`Removed ${gone.name || gone.addr}`, {
        action: { label: 'Undo', run: () => api.patch(`/contacts/${gone.id}`, { hidden: false, saved: gone.saved, name: gone.customName, notes: gone.notes, starred: gone.starred }).then(() => load()).catch(errorToast) },
      });
      load();
    } catch (e) {
      errorToast(e);
    }
  }
  async function add(e) {
    e.preventDefault();
    addError = '';
    try {
      const made = await api.post('/contacts', draft);
      adding = false;
      draft = { address: '', name: '' };
      show(made);
      load();
    } catch (err) {
      addError = err.message;
    }
  }
  async function upload(e) {
    const file = e.currentTarget.files?.[0];
    e.currentTarget.value = '';
    if (!file) return;
    try {
      show(await api.upload(`/contacts/${person.id}/photo`, [await squarePicture(file)]));
      await loadPhotos(true);
      load();
    } catch (err) {
      errorToast(err);
    }
  }
  async function clearPhoto() {
    try {
      show(await api.del(`/contacts/${person.id}/photo`));
      await loadPhotos(true);
      load();
    } catch (e) {
      errorToast(e);
    }
  }
  const allMail = () => navigate({ page: 'mail', view: 'search', q: `${person.addr} in:anywhere`, threadId: null });
  const history = (c) =>
    c.sent && c.received ? `${c.sent} sent · ${c.received} received`
      : c.sent ? `${c.sent} sent` : c.received ? `${c.received} received` : 'No mail yet';

  onMount(() => {
    loadPhotos(true);
    load();
  });
  $effect(() => {
    if (contactsUi.open) {
      const id = contactsUi.open;
      contactsUi.open = null;
      open(id);
    }
  });
</script>

<div class="mail-page scroll">
  <div class="inner">
    {#if person}
      <button class="btn ghost small back" onclick={() => (person = null)}><Icon name="back" size={14} /> All contacts</button>
      <div class="head">
        <Avatar addr={person.addr} name={person.name} size={72} version={person.photo ?? 0} />
        <div class="who">
          <h1>{person.name || person.addr.split('@')[0]}</h1>
          <div class="muted num">{person.addr}</div>
          {#if person.customName && person.mailName && person.mailName !== person.customName}<div class="faint small">Signs as {person.mailName}</div>{/if}
        </div>
        <button class="icon-btn" class:on={person.starred} aria-pressed={person.starred} aria-label="Star" title="Star"
                onclick={() => change({ starred: !person.starred })}><Icon name="star" size={18} fill={person.starred ? 'currentColor' : 'none'} /></button>
      </div>
      <div class="acts">
        <button class="btn primary small" onclick={() => openCompose({ to: [{ name: person.name, addr: person.addr }] })}><Icon name="pencil" size={14} /> Write</button>
        <button class="btn small" onclick={allMail}><Icon name="search" size={14} /> All mail</button>
        <label class="btn small"><Icon name="image" size={14} /> {person.photoSource === 'upload' ? 'Change picture' : 'Upload picture'}
          <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" onchange={upload} hidden /></label>
        {#if person.photoSource === 'upload'}<button class="btn small ghost" onclick={clearPhoto}>Remove picture</button>{/if}
        {#if person.hidden}
          <button class="btn small" onclick={() => change({ hidden: false }, 'Restored')}>Restore</button>
        {:else}
          {#if !person.saved && !person.sent}<button class="btn small" onclick={() => change({ saved: true }, 'Added to contacts')}><Icon name="plus" size={14} /> Add to contacts</button>{/if}
          <button class="btn small ghost danger" onclick={remove}><Icon name="trash" size={14} /> Remove</button>
        {/if}
      </div>
      <p class="muted small">
        {history(person)}{person.lastSent ? ` · you last wrote ${shortDate(person.lastSent)}` : ''}{person.lastSeen ? ` · latest mail ${shortDate(person.lastSeen)}` : ''}{person.photoSource ? ` · picture: ${SOURCE[person.photoSource]}` : ''}
      </p>
      <form class="edit" onsubmit={(e) => { e.preventDefault(); change({ name, notes }, 'Saved'); }}>
        <label>Name<input class="input" bind:value={name} placeholder={person.mailName || 'Name'} maxlength="200" /></label>
        <label>Notes<textarea class="input" rows="4" bind:value={notes} maxlength="10000"></textarea></label>
        <button class="btn small" disabled={name === person.customName && notes === person.notes}>Save</button>
      </form>
      <h2>Recent conversations</h2>
      {#if person.threads.length}
        <ul class="list">
          {#each person.threads as t (t.id)}
            <li><button class="row" onclick={() => navigate({ page: 'mail', view: 'all', threadId: t.id })}>
              <span class="grow"><b>{t.subject || '(no subject)'}</b><span class="faint">{t.snippet}</span></span>
              <span class="faint small">{shortDate(t.lastDate)}</span>
            </button></li>
          {/each}
        </ul>
      {:else}
        <p class="faint">No conversations with this address.</p>
      {/if}
    {:else}
      <div class="title">
        <h1>Contacts</h1>
        <button class="btn small" onclick={() => (adding = !adding)}><Icon name="plus" size={14} /> Add contact</button>
      </div>
      <p class="muted">Built from your mail. Pictures come with the email, from your uploads, or from the sources you turn on in
        <a href="/settings?s=mail">Settings → Mail</a>.</p>
      {#if adding}
        <form class="add" onsubmit={add}>
          <input class="input" type="email" bind:value={draft.address} placeholder="name@example.com" aria-label="Email address" required />
          <input class="input" bind:value={draft.name} placeholder="Name" aria-label="Name" />
          <button class="btn primary">Add</button>
        </form>
        {#if addError}<p class="error" role="alert">{addError}</p>{/if}
      {/if}
      <input class="input search" type="search" bind:value={q} oninput={searchSoon} placeholder="Search contacts" aria-label="Search contacts" />
      <div class="tabs" role="tablist">
        {#each TABS as [id, label] (id)}
          <button role="tab" aria-selected={view === id} class:active={view === id} onclick={() => pickView(id)}>
            {label}{#if counts[id]}<span class="faint num">{counts[id]}</span>{/if}
          </button>
        {/each}
      </div>
      {#if loading}
        <div class="empty"><span class="spinner"></span></div>
      {:else if !rows.length}
        <div class="empty faint">{q.trim() ? 'Nobody matches.' : EMPTY[view]}</div>
      {:else}
        <ul class="list">
          {#each rows as c (c.id)}
            <li><button class="row" onclick={() => open(c.id)}>
              <Avatar addr={c.addr} name={c.name} size={34} version={c.photo ?? 0} />
              <span class="grow"><b>{c.name || c.addr.split('@')[0]}</b><span class="faint">{c.addr}</span></span>
              {#if c.starred}<Icon name="star" size={14} fill="currentColor" title="Starred" />{/if}
              <span class="faint small meta">{history(c)}</span>
            </button></li>
          {/each}
        </ul>
        {#if rows.length < total}<button class="btn small more" onclick={() => load(true)}>Show more ({total - rows.length})</button>{/if}
      {/if}
    {/if}
  </div>
</div>

<style>
  .mail-page { flex: 1; min-height: 0; width: 100%; }
  .inner { max-width: 860px; margin: 0 auto; padding: 36px 40px 80px; }
  @media (max-width: 760px) { .inner { padding: 48px 16px 80px; } }
  h1 { font-size: 22px; font-weight: 650; letter-spacing: -0.01em; margin: 0 0 4px; overflow-wrap: anywhere; }
  h2 { font-size: 14px; margin: 28px 0 0; }
  .title { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  .small { font-size: 12.5px; }
  .add { display: flex; flex-wrap: wrap; gap: 8px; margin: 14px 0 0; }
  .add .input { flex: 1 1 200px; width: auto; }
  .error { color: var(--danger); background: var(--danger-soft); padding: 8px 10px; border-radius: 8px; font-size: 13px; }
  .search { margin-top: 14px; }
  .tabs { display: flex; gap: 2px; margin-top: 12px; overflow-x: auto; border-bottom: 1px solid var(--line); }
  .tabs button { display: flex; gap: 6px; border: 0; background: none; padding: 7px 10px; cursor: pointer; color: var(--text-2); white-space: nowrap; border-bottom: 2px solid transparent; font-size: 13px; }
  .tabs button.active { color: var(--text); border-bottom-color: var(--accent); font-weight: 600; }
  .list { list-style: none; margin: 14px 0 0; padding: 0; background: var(--bg-elev); border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
  .list li { border-bottom: 1px solid var(--line); }
  .list li:last-child { border-bottom: 0; }
  .row { display: flex; align-items: center; gap: 12px; width: 100%; padding: 9px 12px; border: 0; background: none; text-align: left; cursor: pointer; color: var(--text); }
  .row:hover { background: var(--bg-hover); }
  .grow { flex: 1; min-width: 0; display: grid; }
  .grow > * { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .grow .faint { font-size: 12.5px; }
  @media (max-width: 560px) { .meta { display: none; } }
  .more { margin-top: 12px; }
  .empty { padding: 40px 0; display: grid; place-items: center; text-align: center; }
  .back { margin-bottom: 14px; }
  .head { display: flex; align-items: center; gap: 16px; }
  .who { flex: 1; min-width: 0; }
  .who .num { overflow-wrap: anywhere; }
  .icon-btn.on { color: var(--accent); }
  .acts { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 16px; }
  .edit { display: grid; gap: 10px; justify-items: start; margin-top: 18px; }
  .edit label { display: grid; gap: 4px; width: 100%; font-size: 12.5px; color: var(--text-2); }
</style>

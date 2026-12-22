<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // Contacts, like Google's (mail/contacts.py): the people you chose, with everyone else you've
  // been in touch with under "Other contacts" and the people you write to most offered to add.
  import { onMount } from 'svelte';
  import { api } from '../api.svelte.js';
  import { errorToast, toast } from '../state.svelte.js';
  import { navigate } from '../router.svelte.js';
  import { openCompose } from '../compose.svelte.js';
  import { shortDate } from '../format.js';
  import { contactsUi, loadPhotos, squarePicture } from '../photos.svelte.js';
  import Avatar from '../components/Avatar.svelte';
  import Icon from '../components/Icon.svelte';

  const TABS = [
    ['contacts', 'Contacts'], ['frequent', 'Frequently contacted'], ['other', 'Other contacts'], ['starred', 'Starred'],
  ];
  const EMPTY = {
    contacts: 'No contacts yet. Add the people you want at hand, or pick from the suggestions above.',
    frequent: 'The people you write to most will show up here.',
    other: 'Everyone you write to or hear from shows up here.',
    starred: 'Star a contact to keep them at hand.',
    hidden: 'Nobody has been removed.',
  };
  const NOTE = {
    contacts: 'People you added or edited.',
    frequent: 'The people you write to most.',
    other: 'Everyone else you’ve emailed or heard from. Add someone to move them to Contacts.',
    starred: '',
    hidden: 'Removed people don’t show up in suggestions as you type. Their mail is untouched.',
  };
  const SOURCE = { upload: 'your upload', email: 'from their email', bimi: 'their company’s logo', gravatar: 'from Gravatar', site: 'their website’s icon' };
  const BLANK = { address: '', name: '', phone: '', company: '', jobTitle: '' };

  let view = $state('contacts');
  let q = $state('');
  let rows = $state([]);
  let total = $state(0);
  let counts = $state({});
  let suggestions = $state([]);
  let loading = $state(true);
  let person = $state(null);
  let editing = $state(false);
  let form = $state({});
  let adding = $state(false);
  let draft = $state({ ...BLANK });
  let addError = $state('');
  let asked = 0;
  let timer;

  const shown = (c) => c.name || c.addr.split('@')[0];
  const letter = (c) => {
    const ch = shown(c).trim().charAt(0).toLocaleUpperCase();
    return /\p{L}/u.test(ch) ? ch : '#';
  };
  const byHistory = $derived(view === 'frequent' || view === 'other');
  const role = (c) => [c.jobTitle, c.company].filter(Boolean).join(', ');
  // Contacts and Starred read like an address book (A, B, C...); the rest keep their order.
  const grouped = $derived.by(() => {
    if (!['contacts', 'starred', 'hidden'].includes(view) || q.trim()) return [['', rows]];
    const out = [];
    const stars = view === 'contacts' ? rows.filter((c) => c.starred) : [];
    if (stars.length) out.push(['Starred', stars]);
    for (const c of rows) {
      const k = letter(c);
      const last = out[out.length - 1];
      if (last && last[0] === k) last[1].push(c);
      else out.push([k, [c]]);
    }
    return out;
  });

  async function load(more = false) {
    const mine = ++asked;
    try {
      const r = await api.get('/contacts/list', { view, q: q.trim(), offset: more ? rows.length : 0 });
      if (mine !== asked) return;
      rows = more ? [...rows, ...r.contacts] : r.contacts;
      total = r.total;
      counts = r.counts;
      if (!more) suggestions = r.suggestions || [];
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
    form = { name: c.customName, phone: c.phone, company: c.company, jobTitle: c.jobTitle, notes: c.notes };
  }
  async function open(id) {
    try {
      editing = false;
      show(await api.get(`/contacts/${id}`));
      document.querySelector('.mail-page.scroll')?.scrollTo(0, 0);
    } catch (e) {
      errorToast(e);
    }
  }
  async function change(changes, message) {
    try {
      const updated = await api.patch(`/contacts/${person.id}`, changes);
      const typed = { ...form };
      show(updated);
      if (editing && !('name' in changes)) form = typed; // starring mustn't throw away what you're typing
      if (message) toast(message);
      load();
    } catch (e) {
      errorToast(e);
    }
  }
  async function save(e) {
    e.preventDefault();
    await change({ ...form }, 'Saved');
    editing = false;
  }
  async function quick(c, changes, message) {
    try {
      await api.patch(`/contacts/${c.id}`, changes);
      if (message) toast(message);
      load();
    } catch (e) {
      errorToast(e);
    }
  }
  async function addAll() {
    const all = suggestions;
    try {
      await Promise.all(all.map((c) => api.patch(`/contacts/${c.id}`, { saved: true })));
      toast(`Added ${all.length} contact${all.length === 1 ? '' : 's'}`);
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
      toast(`Removed ${shown(gone)}`, {
        action: {
          label: 'Undo',
          run: () => api.patch(`/contacts/${gone.id}`, {
            hidden: false, saved: gone.saved, name: gone.customName, notes: gone.notes, starred: gone.starred,
            phone: gone.phone, company: gone.company, jobTitle: gone.jobTitle,
          }).then(() => load()).catch(errorToast),
        },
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
      draft = { ...BLANK };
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
  const write = (c) => openCompose({ to: [{ name: c.name, addr: c.addr }] });
  const allMail = () => navigate({ page: 'mail', view: 'search', q: `${person.addr} in:anywhere`, threadId: null });
  const history = (c) =>
    c.sent && c.received ? `${c.sent} sent · ${c.received} received`
      : c.sent ? `${c.sent} sent` : c.received ? `${c.received} received` : 'No mail yet';
  const since = (iso) => (iso ? new Date(iso).toLocaleDateString([], { month: 'long', year: 'numeric' }) : '');
  const yours = (c) => c.saved || c.starred;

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
      <div class="bar">
        <button class="btn ghost small" onclick={() => { person = null; editing = false; }}><Icon name="back" size={14} /> Contacts</button>
        <span class="grow"></span>
        <button class="icon-btn" class:on={person.starred} aria-pressed={person.starred} aria-label={person.starred ? 'Unstar' : 'Star'} title={person.starred ? 'Unstar' : 'Star'}
                onclick={() => change({ starred: !person.starred })}><Icon name="star" size={18} fill={person.starred ? 'currentColor' : 'none'} /></button>
        {#if !editing && !person.hidden}<button class="btn small" onclick={() => (editing = true)}><Icon name="pencil" size={14} /> Edit</button>{/if}
      </div>

      <header class="hero">
        <label class="pic" title="Change picture">
          <Avatar addr={person.addr} name={person.name} size={112} version={person.photo} brand={person.brand} />
          <span class="pic-edit"><Icon name="image" size={16} /></span>
          <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" onchange={upload} hidden />
        </label>
        <h1>{shown(person)}</h1>
        {#if role(person)}<div class="muted">{role(person)}</div>{/if}
        {#if person.customName && person.mailName && person.mailName !== person.customName}<div class="faint small">Signs as {person.mailName}</div>{/if}
        <div class="labels">
          {#if person.hidden}<span class="chip">Removed</span>
          {:else if yours(person)}<span class="chip">Contact</span>
          {:else}<span class="chip">Other contact</span>{/if}
          {#if person.automated}<span class="chip" title="Their newest mail looks sent by a machine (a newsletter or no-reply address)">Automated</span>{/if}
        </div>
        <div class="acts">
          <button class="act" onclick={() => write(person)}><span class="circle"><Icon name="mail" size={18} /></span>Email</button>
          {#if person.phone}<a class="act" href={`tel:${person.phone.replace(/[^\d+]/g, '')}`}><span class="circle"><Icon name="phone" size={18} /></span>Call</a>{/if}
          <button class="act" onclick={allMail}><span class="circle"><Icon name="search" size={18} /></span>All mail</button>
          {#if person.hidden}
            <button class="act" onclick={() => change({ hidden: false }, 'Restored')}><span class="circle"><Icon name="undo" size={18} /></span>Restore</button>
          {:else if !yours(person)}
            <button class="act" onclick={() => change({ saved: true }, 'Added to contacts')}><span class="circle accent"><Icon name="userPlus" size={18} /></span>Add</button>
          {/if}
        </div>
      </header>

      {#if editing}
        <form class="card edit" onsubmit={save}>
          <h2>Edit contact</h2>
          <label><span><Icon name="contacts" size={15} /></span><input class="input" bind:value={form.name} placeholder={person.mailName || 'Name'} maxlength="200" aria-label="Name" /></label>
          <label><span><Icon name="phone" size={15} /></span><input class="input" type="tel" bind:value={form.phone} placeholder="Phone" maxlength="64" aria-label="Phone" /></label>
          <label><span><Icon name="company" size={15} /></span><input class="input" bind:value={form.company} placeholder="Company" maxlength="200" aria-label="Company" /></label>
          <label><span><Icon name="job" size={15} /></span><input class="input" bind:value={form.jobTitle} placeholder="Job title" maxlength="200" aria-label="Job title" /></label>
          <label class="top"><span><Icon name="note" size={15} /></span><textarea class="input" rows="4" bind:value={form.notes} placeholder="Notes" maxlength="10000" aria-label="Notes"></textarea></label>
          <div class="pic-row">
            <label class="btn small"><Icon name="image" size={14} /> {person.photoSource === 'upload' ? 'Change picture' : 'Upload picture'}
              <input type="file" accept="image/png,image/jpeg,image/gif,image/webp" onchange={upload} hidden /></label>
            {#if person.photoSource === 'upload'}<button type="button" class="btn small ghost" onclick={clearPhoto}>Remove picture</button>{/if}
            {#if person.photoSource && person.photoSource !== 'upload'}<span class="faint small">Picture: {SOURCE[person.photoSource]}</span>{/if}
          </div>
          <div class="foot">
            <button type="button" class="btn small ghost danger-text" onclick={remove}><Icon name="trash" size={14} /> Remove contact</button>
            <span class="grow"></span>
            <button type="button" class="btn small ghost" onclick={() => { editing = false; show(person); }}>Cancel</button>
            <button class="btn small primary">Save</button>
          </div>
        </form>
      {:else}
        <section class="card">
          <h2>Contact details</h2>
          <ul class="facts">
            <li><Icon name="mail" size={16} /><button class="link num" onclick={() => write(person)}>{person.addr}</button></li>
            {#if person.phone}<li><Icon name="phone" size={16} /><a class="link num" href={`tel:${person.phone.replace(/[^\d+]/g, '')}`}>{person.phone}</a></li>{/if}
            {#if person.company}<li><Icon name="company" size={16} /><span>{person.company}</span></li>{/if}
            {#if person.jobTitle}<li><Icon name="job" size={16} /><span>{person.jobTitle}</span></li>{/if}
            {#if !person.phone && !person.company && !person.jobTitle && !person.hidden}
              <li class="faint"><Icon name="plus" size={16} /><button class="link" onclick={() => (editing = true)}>Add phone, company or job title</button></li>
            {/if}
          </ul>
          {#if person.notes}<p class="notes">{person.notes}</p>{/if}
        </section>
        <section class="card">
          <h2>History</h2>
          <p class="muted small">
            {history(person)}{person.firstSeen ? ` · since ${since(person.firstSeen)}` : ''}{person.lastSent ? ` · you last wrote ${shortDate(person.lastSent)}` : ''}{person.lastSeen ? ` · latest mail ${shortDate(person.lastSeen)}` : ''}
          </p>
          {#if person.threads.length}
            <ul class="convos">
              {#each person.threads as t (t.id)}
                <li><button class="convo" onclick={() => navigate({ page: 'mail', view: 'all', threadId: t.id })}>
                  <span class="grow"><b>{t.subject || '(no subject)'}</b><span class="faint">{t.snippet}</span></span>
                  <span class="faint small">{shortDate(t.lastDate)}</span>
                </button></li>
              {/each}
            </ul>
          {:else}
            <p class="faint small">No conversations with this address.</p>
          {/if}
        </section>
      {/if}
    {:else}
      <div class="title">
        <h1>Contacts {#if counts.contacts}<span class="faint num count">{counts.contacts}</span>{/if}</h1>
        <button class="btn primary small" onclick={() => (adding = !adding)}><Icon name="userPlus" size={14} /> Create contact</button>
      </div>

      {#if adding}
        <form class="card add" onsubmit={add}>
          <h2>New contact</h2>
          <div class="add-grid">
            <input class="input" bind:value={draft.name} placeholder="Name" aria-label="Name" />
            <input class="input" type="email" bind:value={draft.address} placeholder="Email" aria-label="Email address" required />
            <input class="input" type="tel" bind:value={draft.phone} placeholder="Phone" aria-label="Phone" />
            <input class="input" bind:value={draft.company} placeholder="Company" aria-label="Company" />
          </div>
          {#if addError}<p class="error" role="alert">{addError}</p>{/if}
          <div class="foot"><span class="grow"></span>
            <button type="button" class="btn small ghost" onclick={() => { adding = false; addError = ''; }}>Cancel</button>
            <button class="btn small primary">Save</button>
          </div>
        </form>
      {/if}

      <div class="searchbox">
        <Icon name="search" size={16} />
        <input type="search" bind:value={q} oninput={searchSoon} placeholder="Search by name, email, phone or company" aria-label="Search contacts" />
      </div>
      <div class="tabs" role="tablist">
        {#each TABS as [id, label] (id)}
          <button role="tab" aria-selected={view === id} class:active={view === id} onclick={() => pickView(id)}>
            {label}{#if counts[id] && id !== 'contacts'}<span class="faint num">{counts[id]}</span>{/if}
          </button>
        {/each}
      </div>
      {#if NOTE[view]}<p class="faint small note">{NOTE[view]}</p>{/if}

      {#if view === 'contacts' && !q.trim() && suggestions.length}
        <section class="card suggest">
          <div class="suggest-head">
            <div><h2>Suggestions</h2><p class="faint small">People you write to often who aren’t in your contacts.</p></div>
            {#if suggestions.length > 1}<button class="btn small" onclick={addAll}>Add all</button>{/if}
          </div>
          <ul>
            {#each suggestions as c (c.id)}
              <li>
                <button class="who" onclick={() => open(c.id)}>
                  <Avatar addr={c.addr} name={c.name} size={32} version={c.photo} brand={c.brand} />
                  <span class="grow"><b>{shown(c)}</b><span class="faint">{c.addr}</span></span>
                </button>
                <button class="btn small" onclick={() => quick(c, { saved: true }, `Added ${shown(c)}`)}><Icon name="userPlus" size={14} /> Add</button>
                <button class="icon-btn small" aria-label={`Not now for ${shown(c)}`} title="Not now" onclick={() => quick(c, { dismissed: true })}><Icon name="close" size={15} /></button>
              </li>
            {/each}
          </ul>
        </section>
      {/if}

      {#if loading}
        <div class="empty"><span class="spinner"></span></div>
      {:else if !rows.length}
        <div class="empty faint">{q.trim() ? 'Nobody matches.' : EMPTY[view]}</div>
      {:else}
        <div class="table" role="list">
          <div class="thead" aria-hidden="true">
            <span>Name</span><span>Email</span>
            {#if byHistory}<span>Mail</span><span>Latest</span>{:else}<span>Phone</span><span>Job title & company</span>{/if}
          </div>
          {#each grouped as [head, list] (head + list[0].id)}
            {#if head}<div class="group">{head}</div>{/if}
            {#each list as c (c.id)}
              <div class="tr" role="listitem">
                <button class="cell-main" onclick={() => open(c.id)}>
                  <Avatar addr={c.addr} name={c.name} size={34} version={c.photo} brand={c.brand} />
                  <span class="grow"><b>{shown(c)}</b><span class="faint sub">{byHistory ? history(c) : c.addr}</span></span>
                </button>
                <span class="cell num faint">{c.addr}</span>
                {#if byHistory}
                  <span class="cell num faint">{history(c)}</span>
                  <span class="cell num faint">{c.lastSeen ? shortDate(c.lastSeen) : ''}</span>
                {:else}
                  <span class="cell num faint">{c.phone}</span>
                  <span class="cell faint">{role(c)}</span>
                {/if}
                <span class="tools">
                  {#if !yours(c) && view !== 'hidden'}<button class="icon-btn small" aria-label={`Add ${shown(c)} to contacts`} title="Add to contacts" onclick={() => quick(c, { saved: true }, `Added ${shown(c)}`)}><Icon name="userPlus" size={15} /></button>{/if}
                  <button class="icon-btn small" class:on={c.starred} aria-label={c.starred ? 'Unstar' : 'Star'} title={c.starred ? 'Unstar' : 'Star'} onclick={() => quick(c, { starred: !c.starred })}><Icon name="star" size={15} fill={c.starred ? 'currentColor' : 'none'} /></button>
                  <button class="icon-btn small" aria-label={`Email ${shown(c)}`} title="Email" onclick={() => write(c)}><Icon name="mail" size={15} /></button>
                </span>
              </div>
            {/each}
          {/each}
        </div>
        {#if rows.length < total}<button class="btn small more" onclick={() => load(true)}>Show more ({total - rows.length})</button>{/if}
      {/if}
      <p class="faint small foot-note">
        {#if view === 'hidden'}<button class="link" onclick={() => pickView('contacts')}>Back to contacts</button>
        {:else}<button class="link" onclick={() => pickView('hidden')}>Removed contacts{counts.hidden ? ` (${counts.hidden})` : ''}</button>{/if}
        · Pictures come with the email, from your uploads, from companies’ published logos, or from the sources you turn on in
        <a href="/settings?s=mail">Settings → Mail</a>.
      </p>
    {/if}
  </div>
</div>

<style>
  .mail-page { flex: 1; min-height: 0; width: 100%; }
  .inner { max-width: 1040px; margin: 0 auto; padding: 32px 40px 80px; }
  @media (max-width: 760px) { .inner { padding: 48px 16px 80px; } }
  h1 { font-size: 22px; font-weight: 650; letter-spacing: -0.01em; margin: 0; overflow-wrap: anywhere; }
  h1 .count { font-size: 15px; font-weight: 500; margin-left: 6px; }
  h2 { font-size: 13px; font-weight: 600; margin: 0 0 10px; }
  .small { font-size: 12.5px; }
  .grow { flex: 1; min-width: 0; }
  .title { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  .card { background: var(--bg-elev); border: 1px solid var(--line); border-radius: var(--r-lg); padding: 16px 18px; margin-top: 16px; }
  .link { border: 0; background: none; padding: 0; color: var(--accent); cursor: pointer; font: inherit; text-decoration: none; }
  .link:hover { text-decoration: underline; }
  .chip { font-size: 11.5px; padding: 2px 8px; border-radius: var(--r-sm); background: var(--bg-hover); color: var(--text-2); }
  .error { color: var(--danger); background: var(--danger-soft); padding: 8px 10px; border-radius: var(--r-sm); font-size: 13px; }
  .foot { display: flex; align-items: center; gap: 6px; margin-top: 14px; }

  /* list */
  .add-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  @media (max-width: 560px) { .add-grid { grid-template-columns: 1fr; } }
  .searchbox { display: flex; align-items: center; gap: 10px; margin-top: 16px; padding: 0 14px; height: 42px; border-radius: var(--r-sm);
    background: var(--bg); color: var(--text-2); border: 1px solid var(--field-border); }
  .searchbox:hover { border-color: color-mix(in srgb, var(--field-border) 70%, var(--text)); }
  .searchbox:focus-within { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
  .searchbox input { flex: 1; border: 0; background: none; outline: none; color: var(--text); font: inherit; font-size: 14px; }
  .tabs { display: flex; gap: 2px; margin-top: 12px; overflow-x: auto; border-bottom: 1px solid var(--line); }
  .tabs button { display: flex; gap: 6px; border: 0; background: none; padding: 8px 10px; cursor: pointer; color: var(--text-2); white-space: nowrap; border-bottom: 2px solid transparent; font-size: 13px; }
  .tabs button.active { color: var(--text); border-bottom-color: var(--accent); font-weight: 600; }
  .note { margin: 10px 0 0; }
  .suggest-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
  .suggest-head p { margin: -6px 0 6px; }
  .suggest ul { list-style: none; margin: 0; padding: 0; }
  .suggest li { display: flex; align-items: center; gap: 6px; padding: 4px 0; }
  .who { display: flex; align-items: center; gap: 12px; flex: 1; min-width: 0; border: 0; background: none; padding: 4px; border-radius: var(--r-sm); text-align: left; cursor: pointer; color: var(--text); }
  .who:hover { background: var(--bg-hover); }
  .who .grow, .cell-main .grow { display: grid; }
  .who .grow > *, .cell-main .grow > * { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .who .faint, .sub { font-size: 12.5px; }

  .table { margin-top: 10px; }
  .thead, .tr { display: grid; grid-template-columns: minmax(220px, 1.4fr) 1.3fr 0.8fr 1fr 96px; align-items: center; gap: 12px; }
  .thead { padding: 6px 12px; font-size: 12px; color: var(--text-3); border-bottom: 1px solid var(--line); }
  .thead span:first-child { padding-left: 46px; }
  .group { padding: 14px 12px 4px; font-size: 12px; font-weight: 650; color: var(--text-2); }
  .tr { padding: 0 12px; border-radius: var(--r-sm); min-height: 50px; }
  .tr:hover { background: var(--bg-hover); }
  .cell-main { display: flex; align-items: center; gap: 12px; min-width: 0; border: 0; background: none; padding: 8px 0; text-align: left; cursor: pointer; color: var(--text); }
  .cell { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; }
  .sub { display: none; }
  .tools { display: flex; justify-content: flex-end; gap: 2px; opacity: 0; transition: opacity 0.12s; }
  .tr:hover .tools, .tr:focus-within .tools { opacity: 1; }
  .tools .on { color: var(--accent); }
  .icon-btn.on { color: var(--accent); }
  @media (max-width: 900px) {
    .thead { display: none; }
    .tr { grid-template-columns: 1fr auto; }
    .cell { display: none; }
    .sub { display: block; }
    .tools { opacity: 1; }
  }
  @media (hover: none) { .tools { opacity: 1; } }
  .more { margin-top: 12px; }
  .empty { padding: 48px 0; display: grid; place-items: center; text-align: center; }
  .foot-note { margin-top: 28px; }

  /* one person */
  .bar { display: flex; align-items: center; gap: 6px; }
  .hero { display: grid; justify-items: center; text-align: center; gap: 4px; margin-top: 8px; }
  .pic { position: relative; cursor: pointer; border-radius: 50%; margin-bottom: 10px; }
  .pic-edit { position: absolute; right: 2px; bottom: 2px; width: 30px; height: 30px; border-radius: 50%; display: grid; place-items: center;
    background: var(--bg-elev); color: var(--text-2); box-shadow: 0 0 0 1px var(--line), var(--shadow); opacity: 0; transition: opacity 0.12s; }
  .pic:hover .pic-edit, .pic:focus-within .pic-edit { opacity: 1; }
  @media (hover: none) { .pic-edit { opacity: 1; } }
  .hero h1 { font-size: 26px; }
  .labels { display: flex; gap: 6px; margin-top: 6px; }
  .acts { display: flex; gap: 18px; margin-top: 16px; }
  .act { display: grid; justify-items: center; gap: 6px; border: 0; background: none; color: var(--text-2); font-size: 12px; cursor: pointer; text-decoration: none; }
  .circle { width: 42px; height: 42px; border-radius: var(--r-md); display: grid; place-items: center; background: var(--bg-hover); color: var(--text); transition: background 0.12s; }
  .act:hover .circle { background: var(--accent-soft); color: var(--accent); }
  .circle.accent { background: var(--accent-soft); color: var(--accent); }
  .hero + .card, .hero + form { margin-top: 24px; }
  .card { max-width: 640px; margin-left: auto; margin-right: auto; }
  .inner > .card:not(.edit):not(.suggest):not(.add) { max-width: 640px; }
  .suggest, .add { max-width: none; }
  .facts { list-style: none; margin: 0; padding: 0; display: grid; gap: 10px; }
  .facts li { display: flex; align-items: center; gap: 14px; color: var(--text-2); }
  .facts li > :not(:first-child) { color: var(--text); overflow-wrap: anywhere; }
  .facts li.faint > :not(:first-child) { color: var(--accent); }
  .notes { white-space: pre-wrap; margin: 14px 0 0; padding-top: 12px; border-top: 1px solid var(--line); font-size: 13.5px; }
  .convos { list-style: none; margin: 8px -10px 0; padding: 0; }
  .convo { display: flex; align-items: center; gap: 12px; width: 100%; padding: 8px 10px; border: 0; border-radius: var(--r-sm); background: none; text-align: left; cursor: pointer; color: var(--text); }
  .convo:hover { background: var(--bg-hover); }
  .convo .grow { display: grid; }
  .convo .grow > * { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .convo .faint { font-size: 12.5px; }
  .edit label { display: flex; align-items: center; gap: 14px; margin-top: 8px; }
  .edit label.top { align-items: flex-start; }
  .edit label.top > span { padding-top: 9px; }
  .edit label > span { color: var(--text-2); display: grid; }
  .edit .input { flex: 1; width: auto; }
  .pic-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 14px 0 0 29px; }
  .danger-text { color: var(--danger); }
</style>

<script>
  // @ts-nocheck: plain JavaScript (ported from Manifest).
  // Settings → Mail: connect the account, writing and reading preferences,
  // images, templates, block list, phishing rules and changes that failed.
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { CircleAlert, CircleCheck, KeyRound, Plug, Unplug } from '@lucide/svelte';
  import { ui } from '#lib/state/ui.svelte.ts';
  import { api } from './api.svelte.js';
  import { loadMailStatus, mailStatus } from './status.svelte.js';
  import { account as prefsSrv, dropMailCache, loadAccountPrefs, prefs, saveAccountPrefs, savePrefs } from './state.svelte.js';
  import { loadTemplates, templates } from './templates.svelte.js';
  import PrivateModels from './PrivateModels.svelte';

  const PROVIDERS = [
    { id: 'purelymail', name: 'Purelymail', imap_host: 'imap.purelymail.com', imap_port: 993, smtp_host: 'smtp.purelymail.com', smtp_port: 465, smtp_security: 'ssl', authserv_id: 'purelymail.com' },
    { id: 'fastmail', name: 'Fastmail', imap_host: 'imap.fastmail.com', imap_port: 993, smtp_host: 'smtp.fastmail.com', smtp_port: 465, smtp_security: 'ssl', hint: 'Use an app password (Fastmail → Settings → Privacy & Security).' },
    { id: 'gmail', name: 'Gmail', imap_host: 'imap.gmail.com', imap_port: 993, smtp_host: 'smtp.gmail.com', smtp_port: 465, smtp_security: 'ssl', authserv_id: 'mx.google.com', server_saves_sent: true, hint: 'Use an app password (Google Account → Security → App passwords). IMAP must be on in Gmail settings.' },
    { id: 'icloud', name: 'iCloud', imap_host: 'imap.mail.me.com', imap_port: 993, smtp_host: 'smtp.mail.me.com', smtp_port: 587, smtp_security: 'starttls', hint: 'Use an app-specific password (appleid.apple.com).' },
    { id: 'other', name: 'Other', imap_host: '', imap_port: 993, smtp_host: '', smtp_port: 465, smtp_security: 'ssl' },
  ];
  const blank = { address: '', login: '', from_name: '', imap_host: '', imap_port: 993, smtp_host: '', smtp_port: 465, smtp_security: 'ssl',
                  tls_verify: true, server_saves_sent: false, authserv_id: '', aliases: [] };

  // One part at a time instead of one long page; the part is in the address (?s=mail&m=…), so a link or reload keeps it.
  const PARTS = [['account', 'Account'], ['sorting', 'Sorting'], ['writing', 'Writing'], ['reading', 'Reading'], ['privacy', 'Privacy']];
  const part = $derived(PARTS.some(([k]) => k === page.url.searchParams.get('m')) ? page.url.searchParams.get('m') : 'account');
  function pickPart(k) {
    const u = new URL(page.url);
    u.searchParams.set('m', k);
    goto(u.pathname + u.search, { replaceState: true, reset: false });
  }

  let form = $state({ ...blank });
  let aliases = $state('');
  let password = $state('');
  let provider = $state('');
  let advanced = $state(false);
  let busy = $state('');
  let test = $state(null); // {ok, text}
  let trusted = $state([]);
  let rules = $state(null);
  let failed = $state([]);
  let filled = false;
  // Send mail as (mail/identities.py).
  let idents = $state([]);
  const blankIdent = { address: '', name: '', via: 'gmail', smtpHost: 'smtp.gmail.com', smtpPort: 465, smtpSecurity: 'ssl', login: '', password: '' };
  let ident = $state(null); // the add form, or null
  let identBusy = $state('');
  let identMsg = $state(null); // {ok, text}

  const st = $derived(mailStatus.data);
  const twofa = $derived(st?.two_factor);
  const ready = $derived(!!(twofa?.enabled && twofa?.session_verified));
  const acct = $derived(st?.account);
  const hint = $derived(PROVIDERS.find((p) => p.id === provider)?.hint || '');

  function fill(a) {
    if (!a || filled || !('imap_host' in a)) return;
    filled = true;
    form = { ...blank, ...Object.fromEntries(Object.keys(blank).map((k) => [k, a[k] ?? blank[k]])) };
    aliases = (a.aliases || []).join(', ');
    provider = PROVIDERS.find((p) => p.imap_host && p.imap_host === a.imap_host)?.id || (a.imap_host ? 'other' : '');
  }
  $effect(() => fill(acct));

  async function loadAll() {
    await loadMailStatus();
    if (!ready) return;
    loadAccountPrefs();
    loadTemplates();
    try {
      [trusted, rules, failed, idents] = await Promise.all([api.get('/trusted-senders'), api.get('/risk/rules'), api.get('/ops/failed'),
        api.get('/identities')]);
      loadFace();
    } catch {
      /* not connected yet */
    }
  }
  onMount(loadAll);

  function identVia(v) {
    ident.via = v;
    if (v === 'gmail') Object.assign(ident, { smtpHost: 'smtp.gmail.com', smtpPort: 465, smtpSecurity: 'ssl' });
    if (v === 'account') Object.assign(ident, { smtpHost: '', password: '' });
    if (v === 'other') Object.assign(ident, { smtpHost: '', smtpPort: 465, smtpSecurity: 'ssl' });
  }
  async function addIdent() {
    identBusy = 'save';
    identMsg = null;
    try {
      const { via, ...data } = ident;
      const saved = await api.post('/identities', data);
      if (saved.ownServer) await api.post(`/identities/${saved.id}/test`);
      idents = await api.get('/identities');
      identMsg = { ok: true, text: saved.ownServer ? `Signed in to ${saved.smtpHost}. You can send as ${saved.address}.` : `You can send as ${saved.address}.` };
      ident = null;
    } catch (e) {
      identMsg = { ok: false, text: e.message };
      idents = await api.get('/identities').catch(() => idents);
    } finally {
      identBusy = '';
    }
  }
  async function testIdent(i) {
    identBusy = 't' + i.id;
    identMsg = null;
    try {
      await api.post(`/identities/${i.id}/test`);
      identMsg = { ok: true, text: `Signed in to ${i.smtpHost}.` };
    } catch (e) {
      identMsg = { ok: false, text: e.message };
    } finally {
      identBusy = '';
    }
  }
  async function removeIdent(i) {
    if (!(await ui.confirm({ title: `Stop sending as ${i.address}?`, message: 'Mail you already sent is not affected.', confirmLabel: 'Remove' }))) return;
    await api.del(`/identities/${i.id}`);
    idents = idents.filter((x) => x.id !== i.id);
  }

  // Your picture on outgoing mail (mail/face.py): scaled to 48×48 here, since the server has no image
  // library; it reduces the colours until the PNG fits in a Face header and sends back what mail will carry.
  let face = $state(null);
  let faceBusy = $state(false);
  let faceMsg = $state('');
  let gravatar = $state(null);
  async function loadFace() {
    try {
      face = await api.get('/face');
    } catch {
      /* leave it out */
    }
  }
  async function pickFace(e) {
    const file = e.currentTarget.files?.[0];
    e.currentTarget.value = '';
    if (!file) return;
    faceBusy = true;
    faceMsg = '';
    try {
      const img = await createImageBitmap(file);
      const side = Math.min(img.width, img.height); // the middle square, like a profile picture
      const c = document.createElement('canvas');
      c.width = c.height = 48;
      const g = c.getContext('2d');
      g.fillStyle = '#fff';
      g.fillRect(0, 0, 48, 48);
      g.imageSmoothingQuality = 'high';
      g.drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, 48, 48);
      const px = g.getImageData(0, 0, 48, 48).data;
      let bin = '';
      for (let i = 0; i < px.length; i++) bin += String.fromCharCode(px[i]);
      face = await api.put('/face', { pixels: btoa(bin) });
    } catch (err) {
      faceMsg = err?.message || 'That picture could not be read.';
    } finally {
      faceBusy = false;
    }
  }
  async function removeFace() {
    face = await api.del('/face');
  }
  async function checkGravatar() {
    gravatar = { busy: true };
    try {
      gravatar = await api.get('/face/gravatar');
    } catch (err) {
      gravatar = { error: err.message };
    }
  }

  function pick(p) {
    provider = p.id;
    const { id, name, hint: _h, ...cfg } = p;
    form = { ...form, ...cfg, server_saves_sent: !!p.server_saves_sent, authserv_id: p.authserv_id || '' };
    test = null;
  }
  function body() {
    return { ...form, aliases: aliases.split(/[,\s]+/).filter(Boolean), ...(password ? { password } : {}) };
  }
  async function run(kind, fn) {
    busy = kind;
    try {
      await fn();
    } catch (e) {
      if (kind === 'test') test = { ok: false, text: e.message };
      else ui.error(e);
    } finally {
      busy = '';
    }
  }
  const doTest = () => run('test', async () => {
    test = null;
    await api.post('/account/test', body());
    test = { ok: true, text: 'Signed in to both servers.' };
  });
  const save = () => run('save', async () => {
    mailStatus.data = { ...(await api.put('/account', { ...body(), enabled: true })), two_factor: twofa };
    dropMailCache();
    password = '';
    ui.toast('Mail account connected. The first download can take a while for a big mailbox.');
    loadAll();
  });
  async function disconnect() {
    const forget = await ui.confirm({
      title: 'Disconnect this mailbox?',
      message: 'Syncing stops and the password is forgotten. Your mail stays on the mail server.',
      confirmLabel: 'Disconnect',
    });
    if (!forget) return;
    const wipe = await ui.confirm({
      title: 'Also remove the downloaded copy?',
      message: 'Deletes the local copy of your messages from this Kern server (snoozes, follow-ups and labels too). Templates, block rules and preferences stay. Choose Cancel to keep it.',
      confirmLabel: 'Remove local copy',
      danger: true,
    });
    run('off', async () => {
      await api.del('/account' + (wipe ? '?forget=1' : ''));
      dropMailCache();
      filled = false;
      await loadMailStatus();
      ui.toast(wipe ? 'Disconnected and removed the local copy.' : 'Disconnected.');
    });
  }
  async function setPref(changes) {
    try {
      await saveAccountPrefs(changes);
    } catch (e) {
      ui.error(e);
    }
  }
  let sigTimer;
  function sigSoon(v) {
    clearTimeout(sigTimer);
    sigTimer = setTimeout(() => setPref({ signature: v }), 600);
  }
  function setLocal(k, v) {
    prefs[k] = v;
    savePrefs();
  }
  async function toggleNotifications() {
    if (!prefs.notifications && 'Notification' in window) {
      if ((await Notification.requestPermission()) !== 'granted') return;
    }
    setLocal('notifications', !prefs.notifications);
  }
  async function untrust(t) {
    try {
      await api.del(`/trusted-senders/${t.id}`);
      trusted = trusted.filter((x) => x.id !== t.id);
    } catch (e) {
      ui.error(e);
    }
  }
  async function delTemplate(t) {
    if (!(await ui.confirm({ title: `Delete the template “${t.name}”?`, confirmLabel: 'Delete', danger: true }))) return;
    try {
      await api.del(`/templates/${t.id}`);
      loadTemplates();
    } catch (e) {
      ui.error(e);
    }
  }
  async function renameTemplate(t, name) {
    if (!name.trim() || name === t.name) return;
    try {
      await api.patch(`/templates/${t.id}`, { name });
      loadTemplates();
    } catch (e) {
      ui.error(e);
    }
  }
  async function opAction(op, action) {
    try {
      await api.post(`/ops/${op.id}`, { action });
      failed = failed.filter((o) => o.id !== op.id);
      ui.toast(action === 'retry' ? 'Trying again' : 'Dismissed');
    } catch (e) {
      ui.error(e);
    }
  }
  function when(iso) {
    return iso ? new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : '–';
  }
</script>

{#snippet seg(value, options, onpick)}
  <div class="seg">{#each options as [v, label] (v)}<button class:on={value === v} onclick={() => onpick(v)}>{label}</button>{/each}</div>
{/snippet}

{#if !st}
  <p class="lede">Loading…</p>
{:else if !st.allowed && !st.connected}
  <p class="lede">An administrator has turned mail off on this server.</p>
{:else if !twofa.enabled || !twofa.session_verified}
  <p class="lede">Read and send your email in Kern, with a local copy for fast search.</p>
  <div class="group">
    <div class="item">
      <div>
        <b class="need"><KeyRound size={15} /> {twofa.enabled ? 'Sign in again with your code' : 'Two-factor sign-in comes first'}</b>
        <span>{twofa.enabled ? 'This browser signed in with your password only. Sign out and back in with your authenticator code to connect or change mail.' : 'Your mailbox will be reachable through Kern, so it needs more than a password. Turn on two-factor sign-in, then come back here.'}</span>
      </div>
      {#if !twofa.enabled}<button class="btn primary" onclick={() => goto('/settings?s=account')}>Set up two-factor</button>{/if}
    </div>
  </div>
{:else}
  <nav class="parts" aria-label="Mail settings">
    {#each PARTS as [k, label] (k)}
      {#if k !== 'sorting' || st.connected}
        <button class:on={part === k} aria-current={part === k ? 'page' : undefined} onclick={() => pickPart(k)}>{label}{#if k === 'account' && failed.length}<i class="dot" aria-label="needs attention"></i>{/if}</button>
      {/if}
    {/each}
  </nav>

  {#if part === 'account'}
  <p class="lede">Kern syncs your mailbox over IMAP and sends over SMTP. The mail server stays the source of truth: changes on your phone show up here and the other way round. Your password is encrypted on this server and never sent back to the browser.</p>

  {#if failed.length}
    <div class="section-title">Changes that couldn't be saved</div>
    <div class="group">
      {#each failed as op (op.id)}
        <div class="item"><div><b>{op.description}</b><span title={op.error}>{op.error.split(':')[0]} · {when(op.failedAt)}</span></div>
          <div class="row"><button class="btn" onclick={() => opAction(op, 'retry')}>Retry</button><button class="btn ghost" onclick={() => opAction(op, 'dismiss')}>Dismiss</button></div></div>
      {/each}
    </div>
  {/if}

  <div class="section-title">Account</div>
  <div class="group">
    {#if st.connected}
      <div class="item">
        <div>
          <b class="ok"><CircleCheck size={15} /> {acct.address}</b>
          <span>
            {#if st.worker?.state === 'error'}Can't reach the server: {st.worker.lastError}
            {:else if st.worker?.state}{st.worker.state === 'idle' ? 'Up to date' : st.worker.detail || st.worker.state}{#if st.worker.heartbeat}{' '}· checked {when(st.worker.heartbeat)}{/if}
            {:else}Waiting for the mail service to pick it up…{/if}
          </span>
        </div>
        <div class="row">
          <a class="btn" href="/mail/inbox">Open mail</a>
          <button class="btn ghost" disabled={!!busy} onclick={disconnect}><Unplug size={14} />Disconnect</button>
        </div>
      </div>
    {/if}
    <div class="item col">
      <div><b>{st.connected ? 'Change settings' : 'Connect a mailbox'}</b><span>Pick your provider, or Other for any IMAP/SMTP server.</span></div>
      <div class="providers">
        {#each PROVIDERS as p (p.id)}<button class="prov" class:on={provider === p.id} onclick={() => pick(p)}>{p.name}</button>{/each}
      </div>
      {#if hint}<p class="hint">{hint}</p>{/if}
    </div>
    <div class="item"><div><b>Email address</b><span>Also the From address.</span></div><input class="input wide" type="email" bind:value={form.address} autocomplete="off" placeholder="you@example.com" /></div>
    <div class="item"><div><b>Password</b><span>{acct?.has_password ? 'Saved. Leave empty to keep it.' : 'Or an app password, if your provider uses them.'}</span></div><input class="input wide" type="password" bind:value={password} autocomplete="new-password" placeholder={acct?.has_password ? '••••••••' : ''} /></div>
    <div class="item"><div><b>Your name</b><span>Shown to people you write to.</span></div><input class="input wide" bind:value={form.from_name} placeholder="Your name" /></div>
    {#if provider === 'other' || advanced}
      <div class="item"><div><b>Incoming (IMAP)</b><span>Always encrypted (TLS), usually port 993.</span></div>
        <div class="row"><input class="input wide" bind:value={form.imap_host} placeholder="imap.example.com" /><input class="input port" type="number" bind:value={form.imap_port} /></div></div>
      <div class="item"><div><b>Outgoing (SMTP)</b><span>SSL/TLS on 465, or STARTTLS on 587.</span></div>
        <div class="row"><input class="input wide" bind:value={form.smtp_host} placeholder="smtp.example.com" /><input class="input port" type="number" bind:value={form.smtp_port} />
          <select class="input sel" bind:value={form.smtp_security}><option value="ssl">SSL/TLS</option><option value="starttls">STARTTLS</option></select></div></div>
    {/if}
    {#if advanced}
      <div class="item"><div><b>Username</b><span>Only if your provider's login isn't your email address.</span></div><input class="input wide" bind:value={form.login} placeholder={form.address} /></div>
      <div class="item"><div><b>Other addresses</b><span>Aliases that also count as you (comma separated).</span></div><input class="input wide" bind:value={aliases} placeholder="me@other.example" /></div>
      <div class="item"><div><b>Server keeps a copy of sent mail</b><span>Turn on if sent messages show up twice in Sent.</span></div><input type="checkbox" bind:checked={form.server_saves_sent} /></div>
      <div class="item"><div><b>Authentication-Results name</b><span>The authserv-id your provider writes into Authentication-Results headers. Only those headers are trusted for the phishing check (others can be forged). Look at a received message's raw source.</span></div><input class="input wide" bind:value={form.authserv_id} placeholder="e.g. purelymail.com" /></div>
      <div class="item"><div><b>Check certificates</b><span>Leave on. Off only for a server with a self-signed certificate you trust.</span></div><input type="checkbox" bind:checked={form.tls_verify} /></div>
    {/if}
    <div class="item">
      <div>
        {#if test}<span class="test" class:good={test.ok} class:bad={!test.ok}>{#if test.ok}<CircleCheck size={13} />{:else}<CircleAlert size={13} />{/if} {test.text}</span>
        {:else}<button class="linklike" onclick={() => (advanced = !advanced)}>{advanced ? 'Fewer options' : 'More options'}</button>{/if}
      </div>
      <div class="row">
        <button class="btn" disabled={!!busy || !form.address || !form.imap_host} onclick={doTest}>{busy === 'test' ? 'Testing…' : 'Test'}</button>
        <button class="btn primary" disabled={!!busy || !form.address || !form.imap_host || !form.smtp_host || (!password && !acct?.has_password)} onclick={save}><Plug size={14} />{busy === 'save' ? 'Saving…' : st.connected ? 'Save' : 'Connect'}</button>
      </div>
    </div>
  </div>

  {#if st.connected}
    <div class="section-title">Send mail as</div>
    <div class="group">
      <div class="item col">
        <div><b>Other addresses you send from</b><span>For example a Gmail address that forwards to this mailbox: add it with Gmail's own server and
          an app password. Mail then leaves through Gmail (so it's signed by Gmail and doesn't land in spam), one copy is
          saved in Sent here, and replies come back through the forward. Nothing arrives twice. Replies are sent from the
          address the email was written to.</span></div>
        {#if idents.length}
          <ul class="list">
            {#each idents as i (i.id)}
              <li><span><b class="inline">{i.name ? `${i.name} <${i.address}>` : i.address}</b><span class="faint"> · {i.ownServer ? `through ${i.smtpHost}` : `through ${acct?.address || 'this account'}`}</span></span>
                {#if i.ownServer}<button class="btn ghost" disabled={!!identBusy} onclick={() => testIdent(i)}>{identBusy === 't' + i.id ? 'Testing…' : 'Test'}</button>{/if}
                <button class="btn ghost" onclick={() => removeIdent(i)}>Remove</button></li>
            {/each}
          </ul>
        {/if}
        {#if identMsg}<span class="test" class:good={identMsg.ok} class:bad={!identMsg.ok}>{#if identMsg.ok}<CircleCheck size={13} />{:else}<CircleAlert size={13} />{/if} {identMsg.text}</span>{/if}
        {#if ident}
          <div class="identform">
            <div class="providers">
              {#each [['gmail', 'Gmail'], ['account', 'This account’s server (an alias)'], ['other', 'Other server']] as [v, label] (v)}
                <button class="prov" class:on={ident.via === v} onclick={() => identVia(v)}>{label}</button>
              {/each}
            </div>
            <div class="row"><input class="input wide" type="email" bind:value={ident.address} placeholder={ident.via === 'gmail' ? 'you@gmail.com' : 'you@example.com'} aria-label="Address" />
              <input class="input wide" bind:value={ident.name} placeholder="Name (optional)" aria-label="Name" /></div>
            {#if ident.via !== 'account'}
              {#if ident.via === 'other'}
                <div class="row"><input class="input wide" bind:value={ident.smtpHost} placeholder="smtp.example.com" aria-label="SMTP server" /><input class="input port" type="number" bind:value={ident.smtpPort} aria-label="Port" />
                  <select class="input sel" bind:value={ident.smtpSecurity} aria-label="Security"><option value="ssl">SSL/TLS</option><option value="starttls">STARTTLS</option></select></div>
                <input class="input wide" bind:value={ident.login} placeholder="Username (if not the address)" aria-label="Username" />
              {/if}
              <input class="input wide" type="password" bind:value={ident.password} autocomplete="new-password" placeholder={ident.via === 'gmail' ? 'Gmail app password' : 'Password'} aria-label="Password" />
              {#if ident.via === 'gmail'}<p class="hint">Google Account → Security → 2-Step Verification → App passwords. Make one called “Kern” and paste it here.</p>{/if}
            {:else}
              <p class="hint">Your provider must let you send as this address (Purelymail: add it as an alias or a custom domain).</p>
            {/if}
            <div class="row">
              <button class="btn primary" disabled={!!identBusy || !ident.address || (ident.via !== 'account' && (!ident.password || !ident.smtpHost))} onclick={addIdent}>{identBusy === 'save' ? 'Checking…' : 'Add address'}</button>
              <button class="btn ghost" onclick={() => { ident = null; identMsg = null; }}>Cancel</button>
            </div>
          </div>
        {:else}
          <div><button class="btn" onclick={() => { ident = { ...blankIdent }; identMsg = null; }}>Add an address</button></div>
        {/if}
      </div>
    </div>
  {/if}
  {/if}

  {#if part === 'sorting' && st.connected}
    <PrivateModels />
  {/if}

  {#if prefsSrv.loaded && part === 'writing'}
    <div class="section-title">Writing</div>
    <div class="group">
      {#if face}
        <div class="item col facebox">
          <div><b>Your picture</b><span>Sent inside each email you write, in a small “Face” header: no attachment, nothing to download. Kern and a
            few other mail apps show it next to your name. Gmail and Outlook don't read it; see below for those.</span></div>
          <div class="row lim">
            {#if face.png}<img class="facepic" src={face.png} alt="You, as your mail carries it" width="48" height="48" />{/if}
            <label class="btn" class:disabled={faceBusy}>{faceBusy ? 'Working…' : face.png ? 'Change picture…' : 'Choose a picture…'}
              <input type="file" accept="image/*" hidden disabled={faceBusy} onchange={pickFace} /></label>
            {#if face.png}<button class="btn ghost" disabled={faceBusy} onclick={removeFace}>Remove</button>
              <span class="faint small-label">48 × 48, {face.bytes} bytes: the colours are reduced so it fits in the header.</span>{/if}
          </div>
          {#if faceMsg}<span class="test bad"><CircleAlert size={13} /> {faceMsg}</span>{/if}
          <p class="hint"><b class="inline">Gravatar.</b> Many apps and websites look your address up on gravatar.com. Sign in there with
            {acct?.address || 'your address'} and upload the same picture.
            <a href="https://gravatar.com/connect/" target="_blank" rel="noopener noreferrer">Open Gravatar</a> ·
            <button class="linkish" disabled={gravatar?.busy} onclick={checkGravatar}>{gravatar?.busy ? 'Checking…' : 'Check mine'}</button>
            {#if gravatar?.has}<span class="grav ok"><img src={gravatar.url} alt="" width="20" height="20" /> Gravatar has a picture for you.</span>
            {:else if gravatar?.has === false}<span class="grav">Gravatar has no picture for {gravatar.address} yet.</span>
            {:else if gravatar?.error}<span class="grav bad">{gravatar.error}</span>{/if}</p>
          <p class="hint"><b class="inline">Gmail.</b> Gmail shows a sender's picture only when the address is a Google account. If yours isn't a Gmail
            address, create a free Google account with it (choose “Use your existing email” at
            <a href="https://accounts.google.com/signup" target="_blank" rel="noopener noreferrer">accounts.google.com/signup</a>) and set a profile
            picture there; Gmail users then see it next to your mail.</p>
        </div>
      {/if}
      <div class="item col"><div><b>Signature</b><span>Plain text, added below new messages after a “-- ” line.</span></div>
        <textarea class="input" rows="3" value={prefsSrv.signature} oninput={(e) => sigSoon(e.currentTarget.value)} placeholder="Your name&#10;example.com"></textarea></div>
      <div class="item"><div><b>Sign replies and forwards too</b></div><input type="checkbox" checked={prefsSrv.signature_on_replies} onchange={(e) => setPref({ signature_on_replies: e.currentTarget.checked })} /></div>
      <div class="item"><div><b>Undo send</b><span>How long a message waits before it really goes out.</span></div>
        {@render seg(prefsSrv.undo_seconds ?? 8, [[0, 'Off'], [5, '5 s'], [8, '8 s'], [15, '15 s'], [30, '30 s']], (v) => setPref({ undo_seconds: v }))}</div>
      <div class="item col"><div><b>Reply templates</b><span>Save one from the composer's template button; insert it there too.</span></div>
        {#if templates.items.length}
          <ul class="list">
            {#each templates.items as t (t.id)}
              <li><input class="input plain" value={t.name} onchange={(e) => renameTemplate(t, e.currentTarget.value)} aria-label="Template name" />
                <span class="faint">{t.uses ? `used ${t.uses}×` : 'unused'}</span><button class="btn ghost" onclick={() => delTemplate(t)}>Delete</button></li>
            {/each}
          </ul>
        {:else}<span class="faint">None yet.</span>{/if}
      </div>
    </div>
  {/if}

  {#if prefsSrv.loaded && part === 'reading'}
    <div class="section-title">Reading</div>
    <div class="group">
      <div class="item"><div><b>Mark as read</b></div>{@render seg(prefsSrv.mark_read, [['open', 'When opened'], ['delay', 'After 2 s'], ['manual', 'Manually']], (v) => setPref({ mark_read: v }))}</div>
      <div class="item"><div><b>After archiving or deleting</b></div>{@render seg(prefsSrv.after_action, [['next', 'Open next'], ['list', 'Back to list']], (v) => setPref({ after_action: v }))}</div>
      <div class="item"><div><b>Layout</b><span>This browser. Split shows the conversation next to the list; full width lets the inbox fill the window and opens a conversation over it, like Gmail.</span></div>
        {@render seg(prefs.readingPane ? 'split' : 'full', [['split', 'Split'], ['full', 'Full width']], (v) => setLocal('readingPane', v === 'split'))}</div>
      <div class="item"><div><b>Fit emails to the theme</b><span>This browser. Emails sit on Kern's background instead of a white sheet; in the dark theme their colors are darkened to match (mail that's dark already keeps its colors). Any email can be shown in its original colors from the message.</span></div><input type="checkbox" checked={prefs.darkEmails} onchange={() => setLocal('darkEmails', !prefs.darkEmails)} /></div>
      <div class="item"><div><b>Desktop notifications</b><span>This browser. A generic “New mail” alert while Kern is in the background; never the sender or subject.</span></div><input type="checkbox" checked={prefs.notifications} onchange={toggleNotifications} /></div>
    </div>
  {/if}

  {#if part === 'privacy'}
  <div class="section-title">Privacy and safety</div>
  <div class="group">
    <div class="item col"><div><b>Images</b><span>Remote images are blocked until you load them. These senders' images load automatically, through Kern's image proxy, so senders never see your address or browser.</span></div>
      {#if trusted.length}
        <ul class="list">{#each trusted as t (t.id)}<li><span>{t.address}</span><button class="btn ghost" onclick={() => untrust(t)}>Remove</button></li>{/each}</ul>
      {:else}<span class="faint">No trusted senders.</span>{/if}
    </div>
    <div class="item"><div><b>Always load remote images</b><span>Don't block remote images. They still load through Kern's image proxy, so senders never see your address or browser, but they can see that a message was opened. Messages scored high risk still stay blocked.</span></div>
      <input type="checkbox" checked={prefsSrv.load_images} onchange={(e) => setPref({ load_images: e.currentTarget.checked })} /></div>
    <div class="item"><div><b>Company logos</b><span>On by default, like Gmail. Companies that strictly authenticate their mail publish a logo in DNS (BIMI); the mail service looks it up once per company and shows it only next to mail that really came from them, so spoofed mail never gets one. Never for gmail.com-style addresses.</span></div>
      <input type="checkbox" aria-label="Company logos" checked={prefsSrv.photos_brand_logos} onchange={(e) => setPref({ photos_brand_logos: e.currentTarget.checked })} /></div>
    <div class="item"><div><b>Contact pictures from Gravatar</b><span>Off by default. The mail service asks gravatar.com for each contact's picture, sending a SHA-256 hash of their address (which can be matched against known addresses). Pictures sent with an email and ones you upload need nothing from outside.</span></div>
      <input type="checkbox" aria-label="Contact pictures from Gravatar" checked={prefsSrv.photos_gravatar} onchange={(e) => setPref({ photos_gravatar: e.currentTarget.checked })} /></div>
    <div class="item"><div><b>Company icons as contact pictures</b><span>On by default. When a sender has no other picture and no company logo, the mail service uses the icon of the website at their company's main domain (noreply@eu.mail.example.com shows example.com's), looked up once per company. Never for gmail.com, proton.me, outlook.com and other shared or alias addresses, and never for senders whose mail went to Junk or looked suspicious. The website sees your server's address, not which email it is for.</span></div>
      <input type="checkbox" aria-label="Company icons as contact pictures" checked={prefsSrv.photos_site_icons} onchange={(e) => setPref({ photos_site_icons: e.currentTarget.checked })} /></div>
    <div class="item"><div><b>Blocked senders</b><span>Mail from them goes straight to Junk, on the mail server too.</span></div><a class="btn" href="/mail/blocklist">Manage</a></div>
    {#if rules}
      <details class="item col rules">
        <summary><b>Phishing checks</b><span>Each message is scored by these rules (headers, sender, link targets, attachment names; never sent anywhere). Medium at {rules.thresholds.medium} points, high at {rules.thresholds.high}.</span></summary>
        <table>
          <tbody>
            {#each rules.rules as r (r.id)}
              <tr class:off={!r.enabled}><td><b>{r.title}</b><span>{r.description}</span></td><td class="w">{r.enabled ? (r.weight > 0 ? '+' : '') + r.weight : 'off'}</td></tr>
            {/each}
          </tbody>
        </table>
        <span class="faint">The weights are in <code>backend/mail/risk/rules.yaml</code> on the server (or the file named by <code>KERN_RISK_RULES_FILE</code>).</span>
      </details>
    {/if}
  </div>
  {/if}
{/if}

<style>
  .parts { display: flex; gap: 4px; flex-wrap: wrap; margin: 0 0 14px; }
  .parts button { position: relative; height: 32px; padding: 0 14px; border: 1px solid var(--border); border-radius: 99px; background: none; color: var(--text-2); font: inherit; font-size: 13px; font-weight: 550; cursor: pointer; }
  .parts button:hover { color: var(--text); background: var(--surface-2); }
  .parts button.on { color: var(--text); background: var(--surface-2); border-color: var(--border-strong, var(--border)); }
  .parts .dot { position: absolute; top: 5px; right: 6px; width: 6px; height: 6px; border-radius: 50%; background: var(--danger, #d33); }
  .group { border: 1px solid var(--border); border-radius: var(--r-sm); margin-bottom: 8px; }
  .item { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 10px 14px; border-top: 1px solid var(--border); flex-wrap: wrap; }
  .item.col { flex-direction: column; align-items: stretch; flex-wrap: nowrap; }
  .item:first-child { border-top: 0; }
  .item > div:first-child { flex: 1; min-width: 220px; }
  .item b { display: block; font-weight: 550; }
  .item span { color: var(--text-3); font-size: 12.5px; }
  a.btn { text-decoration: none; }
  .need, .ok { display: flex !important; align-items: center; gap: 6px; }
  .ok { color: var(--c-green); }
  .row { display: flex; gap: 6px; flex-wrap: wrap; }
  .wide { width: min(280px, 100%); }
  .port { width: 76px; }
  .sel { width: 110px; }
  .seg { display: flex; padding: 2px; border-radius: var(--r-lg); background: var(--surface-2); flex-wrap: wrap; }
  .seg button { padding: 3px 11px; border-radius: var(--r-xs); color: var(--text-2); }
  .seg button.on { background: var(--surface); color: var(--text); box-shadow: 0 0 0 1px var(--border-strong); }
  .providers { display: flex; flex-wrap: wrap; gap: 6px; }
  .prov { padding: 5px 12px; border: 1px solid var(--border-strong); border-radius: var(--radius); color: var(--text-2); }
  .prov.on { border-color: var(--accent); color: var(--text); background: color-mix(in srgb, var(--accent) 10%, transparent); }
  .hint { margin: 0; font-size: 12.5px; color: var(--text-2); }
  .facepic { width: 48px; height: 48px; border-radius: 50%; image-rendering: pixelated; border: 1px solid var(--border); }
  .facebox label.btn { cursor: pointer; }
  .facebox label.disabled { opacity: .5; pointer-events: none; }
  .linkish { border: 0; background: none; padding: 0; color: var(--accent-ink); font-weight: 600; cursor: pointer; font-size: inherit; }
  .linkish:hover { text-decoration: underline; }
  .grav { display: inline-flex !important; align-items: center; gap: 6px; margin-left: 6px; }
  .grav img { border-radius: 50%; }
  .grav.ok { color: var(--c-green) !important; }
  .grav.bad { color: var(--danger) !important; }
  .small-label { font-size: 12px; }
  .test { display: inline-flex !important; align-items: center; gap: 5px; }
  .test.good { color: var(--c-green) !important; }
  .test.bad { color: var(--danger) !important; }
  .linklike { color: var(--accent); font-size: 12.5px; }
  textarea.input { width: 100%; font-family: var(--font-sans); }
  .list { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; }
  .list li { display: flex; align-items: center; gap: 10px; }
  .list li > :first-child { flex: 1; }
  .input.plain { border-color: transparent; background: none; padding-left: 0; }
  .input.plain:focus { border-color: var(--accent); background: var(--bg); padding-left: 8px; }
  .rules summary { cursor: pointer; display: grid; gap: 2px; }
  .rules table { width: 100%; border-collapse: collapse; margin: 8px 0; }
  .rules td { padding: 6px 0; border-top: 1px solid var(--border); vertical-align: top; }
  .rules td span { display: block; }
  .rules td.w { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; padding-left: 12px; color: var(--text-2); }
  .rules tr.off { opacity: 0.55; }
  .identform { display: grid; gap: 8px; padding: 10px; border: 1px dashed var(--border-strong); border-radius: var(--radius); }
  .inline { display: inline !important; }
</style>

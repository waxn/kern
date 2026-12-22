<script>
  // @ts-nocheck: plain JavaScript (ported from Manifest).
  import { navLink, navigate, route } from '../router.svelte.js';
  import {
    agenda, checkNow, clearedToday, contextFolder, syncProgress, errorToast, folderById, info, labelById, list, loadAgenda, loadFolders, loadThreads,
    mailbox, openMailSearch, parcels, setTab, TABS, tab, threadAction, toast, ui, viewAction, viewTitle,
  } from '../state.svelte.js';
  import { displayName, highlight, participantsLabel, searchWords, shortDate, snoozeLabel, timeGroup } from '../format.js';
  import { ago } from '../when.js';
  import { arrivalLabel } from '../packages.js';
  import { addToken, hasToken, hitParts, removeToken } from '../searchQuery.js';
  import Avatar from './Avatar.svelte';
  import { swipe } from '../swipe.js';
  import { startDrag } from '../dnd.js';
  import { api } from '../api.svelte.js';
  import { openDraft } from '../compose.svelte.js';
  import Icon from './Icon.svelte';
  import { copyCode } from '../clipboard.js';

  let { wide } = $props();
  let sentinel = $state();

  // Refresh: spin while Kern asks the mail server, then a check mark.
  let refreshing = $state('idle'); // idle | spin | done
  let doneTimer;
  async function refresh() {
    if (refreshing === 'spin') return;
    clearTimeout(doneTimer);
    refreshing = 'spin';
    const t0 = Date.now();
    try {
      await checkNow();
    } catch {
      /* the list shows its own error */
    }
    await new Promise((r) => setTimeout(r, Math.max(0, 550 - (Date.now() - t0))));
    refreshing = 'done';
    doneTimer = setTimeout(() => (refreshing = 'idle'), 1600);
  }

  const ctx = $derived(folderById(contextFolder()));
  const role = $derived(ctx?.role || '');
  const selecting = $derived(list.selected.size > 0 || list.selectedAll);
  const allSelected = $derived(list.selectedAll || (list.threads.length > 0 && list.selected.size === list.threads.length));
  // How many conversations "select all" reaches: the server counts every view's first page.
  const viewTotal = $derived.by(() => {
    if (list.total != null) return list.total;
    if (ctx) return list.unreadOnly ? ctx.unread : ctx.total;
    if (route.view === 'starred') return mailbox.starred;
    return null;
  });
  // Gmail's "Select all N conversations": offered whenever there's more than what's loaded.
  const canSelectAllInView = $derived(allSelected && !list.selectedAll && (!!list.next || (viewTotal ?? 0) > list.threads.length));
  let selMenu = $state(false);
  function selectWhere(pred) {
    list.selectedAll = false;
    list.selected = new Set(list.threads.filter(pred).map((t) => t.id));
    selMenu = false;
  }
  const unreadHere = $derived(list.threads.filter((t) => t.unread > 0).length);

  // Infinite scroll.
  $effect(() => {
    if (!sentinel) return;
    const io = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting && list.next && !list.loading) loadThreads({ more: true });
    }, { rootMargin: '400px' });
    io.observe(sentinel);
    return () => io.disconnect();
  });

  async function open(t) {
    list.focusIndex = list.threads.indexOf(t);
    if (role === 'drafts') {
      // A draft opens straight in the composer.
      try {
        const d = await api.get(`/threads/${t.id}`);
        const draft = [...d.messages].reverse().find((m) => m.isDraft && m.folder.role === 'drafts');
        if (draft) {
          openDraft(draft.draftId ?? draft);
          return;
        }
      } catch (e) {
        errorToast(e);
        return;
      }
    }
    navigate({ threadId: t.id });
  }
  async function markAllRead() {
    try {
      const r = await api.post(`/folders/${ctx.id}/read-all`);
      for (const t of list.threads) t.unread = 0;
      toast(r.count ? `Marked ${r.count} message${r.count === 1 ? '' : 's'} as read` : 'Nothing unread');
      loadFolders();
    } catch (e) {
      errorToast(e);
    }
  }
  function toggle(t, e) {
    e.stopPropagation();
    list.selectedAll = false;
    const s = new Set(list.selected);
    s.has(t.id) ? s.delete(t.id) : s.add(t.id);
    list.selected = s;
  }
  function toggleAll() {
    if (allSelected) {
      list.selected = new Set();
      list.selectedAll = false;
    } else list.selected = new Set(list.threads.map((t) => t.id));
  }
  function clearSelection() {
    list.selected = new Set();
    list.selectedAll = false;
  }
  function star(t, e) {
    e.stopPropagation();
    threadAction([t.id], t.starred ? 'unstar' : 'star', { silent: true }).catch(() => {});
  }
  function quick(t, action, e) {
    e.stopPropagation();
    threadAction([t.id], action).catch(() => {});
  }
  // The row's ⋮ menu (open on one row at a time): the actions that used to pop up on hover. It is drawn
  // fixed over the whole list (rowMenuAt), since a row clips what spills out of it (its swipe wrapper)
  // and the rows below paint over it; near the bottom of the window it opens upwards.
  let rowMenu = $state(null);
  let rowMenuAt = $state('');
  const ROW_MENU_H = 150;
  function toggleRowMenu(t, e) {
    e.stopPropagation();
    if (rowMenu === t.id) {
      rowMenu = null;
      return;
    }
    const r = e.currentTarget.getBoundingClientRect();
    const left = Math.max(8, Math.min(r.left, window.innerWidth - 180));
    rowMenuAt = r.bottom + 4 + ROW_MENU_H > window.innerHeight && r.top > ROW_MENU_H
      ? `left:${left}px; bottom:${window.innerHeight - r.top + 4}px`
      : `left:${left}px; top:${r.bottom + 4}px`;
    rowMenu = t.id;
  }
  // Copying a sign-in code also marks its conversation read: the code has been used.
  function copyRowCode(t, e) {
    e.stopPropagation();
    copyCode(t.code, toast);
    if (t.unread > 0) threadAction([t.id], 'read', { silent: true }).catch(() => {});
  }
  // Whose picture a row shows: the latest sender who isn't you, else whoever is there.
  function rowPerson(t) {
    const all = t.participants || [];
    const others = all.filter((p) => !p.to && p.addr !== info.address);
    return others[others.length - 1] || all.find((p) => !p.to) || all[0] || { addr: '', name: t.who || '' };
  }
  const VIEW_ACTIONS = new Set(['read', 'unread', 'archive', 'trash', 'star', 'unstar', 'inbox']);
  function bulk(action, extra) {
    if (list.selectedAll && VIEW_ACTIONS.has(action)) {
      viewAction(action).catch(() => {});
      return;
    }
    threadAction([...list.selected], action, extra).catch(() => {});
  }
  function folderChips(t) {
    if (route.view !== 'search' && route.view !== 'all' && route.view !== 'starred' && !route.view.startsWith('l')) return [];
    return (t.folders || []).map(folderById).filter((f) => f && f.role !== 'sent' && f.role !== 'archive');
  }
  const isTrash = $derived(role === 'trash' || role === 'junk');
  const EMPTY = {
    drafts: ['No drafts', 'Unfinished messages are saved here, and on your server.'],
    sent: ['Nothing sent yet', ''],
    archive: ['Nothing archived', 'Press e on a conversation to file it away here.'],
    junk: ['No junk', 'Reported and blocked mail lands here.'],
    trash: ['Trash is empty', ''],
    starred: ['No stars', 'Press s on anything you want to find again quickly.'],
    all: ['No mail yet', 'If this is a fresh setup, the first sync may still be running.'],
    label: ['Nothing with this label', 'Press l on a conversation to label it.'],
    '': ['Empty folder', ''],
  };

  // The ledger line under the title: what's here and what's coming back.
  const subtitle = $derived.by(() => {
    if (route.view === 'search') {
      const n = viewTotal ?? list.threads.length;
      return [`${n.toLocaleString()}${viewTotal == null && list.next ? '+' : ''} ${n === 1 ? 'conversation' : 'conversations'}`];
    }
    if (role === 'snoozed') {
      const next = agenda.snoozes[0];
      return [`${list.threads.length} snoozed`, next ? `next back ${snoozeLabel(next.until)}` : ''].filter(Boolean);
    }
    if (role === 'inbox') {
      const n = ctx?.unread ?? unreadHere;
      const parts = [n ? `${n.toLocaleString()} unread` : 'all read'];
      const soon = agenda.snoozes.filter((s) => new Date(s.until) - Date.now() < 36 * 3600e3);
      if (soon.length) parts.push(`${soon.length} back ${snoozeLabel(soon[0].until).toLowerCase()}`);
      const waiting = agenda.followups.filter((f) => f.status === 'waiting').length;
      if (waiting) parts.push(`waiting on ${waiting} ${waiting === 1 ? 'reply' : 'replies'}`);
      return parts;
    }
    if (role === '') return [unreadHere ? `${unreadHere} unread` : 'all read'];
    const n = viewTotal ?? list.threads.length;
    return [`${n.toLocaleString()}${viewTotal == null && list.next ? '+' : ''} conversations`];
  });
  // Parcels on their way, small, at the top of the Inbox (all of them on the Packages page).
  const strip = $derived(role === 'inbox' ? parcels.active.slice(0, 4) : []);
  const isSearch = $derived(route.view === 'search');
  const SEARCH_FILTERS = [['is:unread', 'Unread'], ['has:attachment', 'Attachments'], ['newer_than:7d', '7 days'], ['newer_than:30d', '30 days'], ['in:anywhere', 'Everywhere']];
  function refine(tok) {
    const q = hasToken(route.q, tok) ? removeToken(route.q, tok) : addToken(route.q, tok);
    if (q.trim()) navigate({ page: 'mail', view: 'search', q, threadId: null });
  }
  function setSort(v) {
    if (list.sort === v) return;
    list.sort = v;
    loadThreads();
  }
  const hits = $derived(route.view === 'search' ? searchWords(route.q) : []);
  const nudges = $derived(role === 'inbox' ? agenda.followups.filter((f) => f.status === 'nudged') : []);
  // Grouping stays while you select, so ticking a box never moves the rows.
  const grouped = $derived(role !== 'snoozed' && !(isSearch && list.sort === 'relevance'));
  const cleared = $derived(list.threads.length === 0 ? clearedToday() : 0);

  async function nudgeDone(f) {
    try {
      await api.post(`/followups/${f.id}`, { action: 'done' });
      loadAgenda();
    } catch (e) {
      errorToast(e);
    }
  }
  function swipeOpts(t) {
    return {
      onRight: () => threadAction([t.id], role === 'archive' || isTrash ? 'inbox' : 'archive').catch(() => {}),
      onLeft: () => (ui.dialog = { type: 'snooze', ids: [t.id] }),
    };
  }
</script>

<div class="head" class:selecting>
  {@render selectBox()}
  {#if selecting}
    <div class="bulk">
      <span class="n num">
        {#if list.selectedAll}
          All {viewTotal != null ? viewTotal.toLocaleString() : ''} selected
          <button class="linkish" onclick={clearSelection}>Clear</button>
        {:else}
          {list.selected.size.toLocaleString()} selected
          {#if canSelectAllInView}
            <button class="linkish" onclick={() => (list.selectedAll = true)}>Select all{viewTotal != null ? ` ${viewTotal.toLocaleString()}` : ''}</button>
          {/if}
        {/if}
      </span>
      <div class="acts">
        {#if role !== 'archive' && !isTrash}<button class="icon-btn" title="Archive (e)" aria-label="Archive" onclick={() => bulk('archive')}><Icon name="archive" /></button>{/if}
        {#if role !== 'snoozed' && !isTrash && !list.selectedAll}<button class="icon-btn" title="Snooze (b)" aria-label="Snooze" onclick={() => (ui.dialog = { type: 'snooze', ids: [...list.selected] })}><Icon name="clock" /></button>{/if}
        {#if list.selectedAll}
          <!-- whole-view actions only: the rest need conversations picked one page at a time -->
        {:else if role === 'junk'}
          <button class="btn small" onclick={() => bulk('not_spam')}>Not spam</button>
        {:else}
          <button class="icon-btn" title="Report spam (!)" aria-label="Report spam" onclick={() => (ui.dialog = { type: 'spam', ids: [...list.selected] })}><Icon name="spam" /></button>
        {/if}
        {#if isTrash && list.selectedAll}
          <!-- delete forever: pick conversations explicitly -->
        {:else if isTrash}
          <button class="btn small danger" onclick={() => (ui.dialog = { type: 'confirm', title: 'Delete forever?', body: `${list.selected.size} conversation(s) will be permanently deleted from the server. This can't be undone.`, action: 'Delete forever', danger: true, submit: () => bulk('delete_forever') })}>Delete forever</button>
        {:else}
          <button class="icon-btn" title="Trash (#)" aria-label="Move to Trash" onclick={() => bulk('trash')}><Icon name="trash" /></button>
        {/if}
        <button class="icon-btn" title="Mark read" aria-label="Mark read" onclick={() => bulk('read', { silent: true })}><Icon name="mailOpen" /></button>
        <button class="icon-btn" title="Mark unread" aria-label="Mark unread" onclick={() => bulk('unread')}><Icon name="mail" /></button>
        {#if !list.selectedAll}
          <button class="icon-btn" title="Move (v)" aria-label="Move" onclick={() => (ui.dialog = { type: 'move', ids: [...list.selected] })}><Icon name="move" /></button>
          <button class="icon-btn" title="Label (l)" aria-label="Label" onclick={() => (ui.dialog = { type: 'label', ids: [...list.selected] })}><Icon name="label" /></button>
        {/if}
      </div>
      <button class="icon-btn" title="Clear selection (Esc)" aria-label="Clear selection" onclick={clearSelection}><Icon name="close" /></button>
    </div>
  {:else}
    <button class="icon-btn refresh" class:spin={refreshing === 'spin'} class:done={refreshing === 'done'} disabled={refreshing === 'spin'}
            title={refreshing === 'done' ? 'Up to date' : 'Check for new mail'} aria-label="Check for new mail" onclick={refresh}>
      {#key refreshing === 'done'}<span class="ricon"><Icon name={refreshing === 'done' ? 'check' : 'refresh'} size={17} /></span>{/key}
    </button>
    <div class="titles">
      {#if isSearch}
        <!-- The words are in the search bar above; this names the view, like a folder's title. -->
        <h2><button class="qbtn" title="Change the search" onclick={() => openMailSearch(route.q)}>Results</button></h2>
      {:else}
        <h2>{viewTitle()}</h2>
      {/if}
      <span class="sub">{#each subtitle as part, i}{#if i}<span class="sep">·</span>{/if}{#if part.href}<a class="sublink" href={part.href} use:navLink>{part.text}</a>{:else}<span>{part}</span>{/if}{/each}</span>
    </div>
    {#if isSearch}
      <div class="seg" role="group" aria-label="Order">
        <button class:on={list.sort !== 'relevance'} aria-pressed={list.sort !== 'relevance'} onclick={() => setSort('date')}>Newest</button>
        <button class:on={list.sort === 'relevance'} aria-pressed={list.sort === 'relevance'} onclick={() => setSort('relevance')}>Best match</button>
      </div>
    {:else}
      <div class="seg" role="group" aria-label="Show" class:off={role === 'snoozed' || role === 'sent' || role === 'drafts'}>
        <button class:on={!list.unreadOnly} aria-pressed={!list.unreadOnly} onclick={() => { list.unreadOnly = false; loadThreads(); }}>All</button>
        <button class:on={list.unreadOnly} aria-pressed={list.unreadOnly} onclick={() => { list.unreadOnly = true; loadThreads(); }}>Unread</button>
      </div>
    {/if}
    <button class="icon-btn" title="Mark all as read" aria-label="Mark all as read" disabled={!ctx || !(ctx.unread || unreadHere)} onclick={markAllRead}><Icon name="mailOpen" size={17} /></button>
  {/if}
</div>

{#if isSearch}
  <div class="filters" role="group" aria-label="Narrow the results">
    {#each SEARCH_FILTERS as [tok, label] (tok)}
      <button class:on={hasToken(route.q, tok)} aria-pressed={hasToken(route.q, tok)} onclick={() => refine(tok)}>{label}</button>
    {/each}
  </div>
{/if}

{#if route.view === 'inbox' && !isSearch}
  <div class="filters tabs" role="tablist" aria-label="Inbox tabs">
    {#each TABS as [key, label] (key)}
      {@const n = key === 'all' ? 0 : (mailbox.tabs?.[key]?.unread ?? 0)}
      <button role="tab" class:on={tab.current === key} aria-selected={tab.current === key}
              onclick={() => { if (tab.current !== key) { setTab(key); loadThreads(); } }}>{label}{#if n > 0}<span class="n">{n > 999 ? '999+' : n}</span>{/if}</button>
    {/each}
  </div>
{/if}

{#snippet selectBox()}
  <div class="selbox">
    <input type="checkbox" checked={allSelected && list.threads.length > 0} indeterminate={selecting && !allSelected} onchange={toggleAll} disabled={!list.threads.length}
           aria-label={allSelected ? 'Select none' : 'Select all'} title={allSelected ? 'Select none' : 'Select all'} />
    <button class="selmenu" aria-label="Select…" aria-haspopup="menu" aria-expanded={selMenu} disabled={!list.threads.length} onclick={() => (selMenu = !selMenu)}><Icon name="chevronDown" size={13} /></button>
    {#if selMenu}
      <!-- svelte-ignore a11y_no_static_element_interactions a11y_click_events_have_key_events -->
      <div class="selscrim" onclick={() => (selMenu = false)}></div>
      <div class="menu" role="menu">
        <button role="menuitem" onclick={() => selectWhere(() => true)}>All loaded ({list.threads.length})</button>
        {#if list.next || (viewTotal ?? 0) > list.threads.length}
          <button role="menuitem" onclick={() => { selectWhere(() => true); list.selectedAll = true; }}>Every conversation{viewTotal != null ? ` (${viewTotal.toLocaleString()})` : ''}</button>
        {/if}
        <button role="menuitem" onclick={() => selectWhere(() => false)}>None</button>
        <button role="menuitem" onclick={() => selectWhere((t) => !t.unread)}>Read</button>
        <button role="menuitem" onclick={() => selectWhere((t) => t.unread > 0)}>Unread</button>
        <button role="menuitem" onclick={() => selectWhere((t) => t.starred)}>Starred</button>
        <button role="menuitem" onclick={() => selectWhere((t) => !t.starred)}>Unstarred</button>
      </div>
    {/if}
  </div>
{/snippet}

{#if isTrash && list.threads.length}
  <div class="notice">
    {role === 'junk' ? 'Junk' : 'Trash'} is emptied by your mail server according to its own rules.
  </div>
{/if}

<div class="scroll rows" class:selecting-rows={selecting} role="list">
  {#if strip.length}
    <div class="parcels" aria-label="Packages on the way">
      {#each strip as p (p.id)}
        <a class="parcel pk-{p.status}" href={p.threadId ? `/mail/inbox/t/${p.threadId}` : '/mail/packages'} use:navLink title={`${p.merchant || p.carrierName}: ${p.statusLabel}`}>
          <Icon name={p.status === 'exception' ? 'shieldAlert' : 'package'} size={13} />
          <span class="pname truncate">{p.merchant || p.carrierName}</span>
          <span class="pwhen">{arrivalLabel(p)}</span>
        </a>
      {/each}
      {#if parcels.active.length > strip.length}<a class="parcel more" href="/mail/packages" use:navLink>+{parcels.active.length - strip.length}</a>{/if}
    </div>
  {/if}
  {#if nudges.length}
    <div class="nudges" aria-label="Waiting for replies">
      {#each nudges as f (f.id)}
        <div class="nudge">
          <Icon name="bell" size={15} />
          <button class="ntext" onclick={() => f.threadId && navigate({ threadId: f.threadId })}>
            <span class="ledger">No reply · sent {ago(new Date(f.sentAt))}</span>
            <span class="nsub">{f.subject || '(no subject)'}</span>
            <span class="nto">to {(f.recipients || []).map((r) => displayName(r)).join(', ') || 'them'}</span>
          </button>
          <button class="icon-btn small" title="Clear" aria-label="Clear nudge" onclick={() => nudgeDone(f)}><Icon name="check" size={15} /></button>
        </div>
      {/each}
    </div>
  {/if}
  {#if list.error}
    <div class="state error">{list.error} <button class="btn small" onclick={() => loadThreads()}>Retry</button></div>
  {:else if list.loading && !list.threads.length}
    <div aria-hidden="true">
      {#each Array(9) as _, i}
        <div class="row skel-row">
          <div class="content">
            <div class="line1"><span class="skel" style:width={`${30 + ((i * 37) % 30)}%`} style:height="11px"></span><span class="skel" style="width:40px;height:10px;margin-left:auto"></span></div>
            <div class="line2"><span class="skel" style:width={`${55 + ((i * 53) % 35)}%`} style:height="10px"></span></div>
          </div>
        </div>
      {/each}
    </div>
  {:else if !list.loading && !list.threads.length}
    <div class="state">
      {#if route.view === 'search'}
        <p class="display big">No matches</p>
        <p class="faint">Nothing for “{route.q}”. Try fewer words, or <code>in:anywhere</code> to include Trash and Junk.</p>
      {:else if ctx && (ctx.syncing || syncProgress[ctx.id])}
        <div class="spinner" style="margin: 0 auto 14px"></div>
        <p class="display big">Fetching your mail…</p>
        <p class="faint">
          {#if syncProgress[ctx.id]}{syncProgress[ctx.id].done.toLocaleString()} of {syncProgress[ctx.id].total.toLocaleString()} messages so far. Newest first.{:else}The first sync is running. Newest messages arrive first.{/if}
        </p>
      {:else if role === 'inbox'}
        <div class="stamp display" aria-hidden="true">All clear</div>
        {#if cleared}
          <p class="cleared">You cleared <b class="num">{cleared}</b> conversation{cleared === 1 ? '' : 's'} today.</p>
        {/if}
        <p class="faint">Nothing needs you right now.{#if agenda.snoozes.length} {agenda.snoozes.length} snoozed will come back {snoozeLabel(agenda.snoozes[0].until).toLowerCase()}.{/if}</p>
      {:else if role === 'snoozed'}
        <p class="display big">Nothing snoozed</p>
        <p class="faint">Press <span class="kbd">b</span> on a conversation to bring it back later.</p>
      {:else}
        {@const empty = EMPTY[route.view.startsWith('l') ? 'label' : role || route.view] || ['Empty', '']}
        <p class="display big">{empty[0]}</p>
        {#if empty[1]}<p class="faint">{empty[1]}</p>{/if}
      {/if}
    </div>
  {/if}

  {#each list.threads as t, i (t.id)}
    {@const person = rowPerson(t)}
    {#if grouped && (i === 0 || timeGroup(list.threads[i - 1].lastDate) !== timeGroup(t.lastDate))}
      <div class="group ledger" role="presentation">{timeGroup(t.lastDate)}</div>
    {/if}
    <div class="swipe-wrap">
    <span class="reveal right"><Icon name={role === 'archive' || isTrash ? 'inbox' : 'archive'} size={18} /> {role === 'archive' || isTrash ? 'Inbox' : 'Archive'}</span>
    <span class="reveal left">Snooze <Icon name="clock" size={18} /></span>
    <div
      use:swipe={swipeOpts(t)}
      draggable={wide ? 'true' : undefined}
      ondragstart={(e) => startDrag(e, list.selected.has(t.id) ? [...list.selected] : [t.id])}
      class="row"
      class:unread={t.unread > 0}
      class:open={route.threadId === t.id}
      class:focus={list.focusIndex === i}
      class:checked={list.selected.has(t.id)}
      data-thread-row={t.id}
      role="listitem"
    >
      <button class="hit" title={t.subject || '(no subject)'} aria-current={route.threadId === t.id ? 'true' : undefined}
              aria-label={`${t.unread ? 'Unread: ' : ''}${t.subject || '(no subject)'}, from ${participantsLabel(t.participants, info.address)}, ${shortDate(t.lastDate)}${t.risk === 'high' ? ', high phishing risk' : ''}${t.starred ? ', starred' : ''}`}
              onclick={() => open(t)}></button>
      <span class="pick">
        <Avatar addr={person.addr} name={person.name} size={34} />
        <input type="checkbox" class="sel" checked={list.selected.has(t.id)} onclick={(e) => toggle(t, e)} aria-label="Select" />
      </span>
      <div class="content">
        <span class="who">
          <span class="dot" aria-hidden="true"></span>
          <span class="whoname">{t.who || participantsLabel(t.participants, info.address)}</span>
          {#if t.count > 1}<span class="cnt num">{t.count}</span>{/if}
        </span>
        <div class="meta">
          {#if t.risk === 'high' || t.risk === 'medium'}
            <span class="risk {t.risk}" title={t.risk === 'high' ? 'High phishing risk' : 'Medium phishing risk'}>
              <Icon name="shieldAlert" size={14} />
            </span>
          {/if}
          {#if t.hasAttachments}<span class="faint clip"><Icon name="clip" size={14} /></span>{/if}
          {#if t.muted}<span class="faint clip" title="Muted"><Icon name="mute" size={14} /></span>{/if}
          {#if t.followup}
            <span class="fup" class:hot={t.followup.status === 'nudged'} title={t.followup.status === 'nudged' ? 'No reply yet' : 'Waiting for a reply'}>
              <Icon name="bell" size={12} />{t.followup.status === 'nudged' ? 'no reply' : ''}
            </span>
          {/if}
          {#if t.package}
            <span class="pkg pk-{t.package.status}" title={`Package: ${t.package.label}`}><Icon name={t.package.status === 'delivered' ? 'check' : 'package'} size={12} /> {t.package.label}</span>
          {/if}
          {#if t.snoozeUntil}
            <span class="snz num" title="Snoozed"><Icon name="clock" size={12} /> {snoozeLabel(t.snoozeUntil)}</span>
          {:else}
            <time class="date num" datetime={t.lastDate}>{shortDate(t.lastDate)}</time>
          {/if}
        </div>
        <div class="line2">
          <span class="subject">{#each highlight(t.subject || '(no subject)', hits) as p}{#if p.hit}<mark>{p.text}</mark>{:else}{p.text}{/if}{/each}</span>
          {#if t.hit}
            <span class="snippet">{#each hitParts(t.hit) as p}{#if p.hit}<mark>{p.text}</mark>{:else}{p.text}{/if}{/each}</span>
          {:else}
            <span class="snippet">{#each highlight(t.snippet, hits) as p}{#if p.hit}<mark>{p.text}</mark>{:else}{p.text}{/if}{/each}</span>
          {/if}
          {#if t.code}
            <button class="otp num" title="Copy the sign-in code" aria-label={`Copy code ${t.code}`}
                    onpointerdown={(e) => e.stopPropagation()}
                    onclick={(e) => copyRowCode(t, e)}>
              <Icon name="copy" size={12} /> {t.code}
            </button>
          {/if}
        </div>
        {#if t.labels.length || folderChips(t).length}
          <div class="chips">
            {#each folderChips(t) as f}<span class="chip">{f.displayName}</span>{/each}
            {#each t.labels as lid}
              {@const l = labelById(lid)}
              {#if l}<span class="chip label" style:--c={l.color || 'var(--text-3)'}>{l.name}</span>{/if}
            {/each}
          </div>
        {/if}
      </div>
      <button class="star" class:on={t.starred} aria-label={t.starred ? 'Unstar' : 'Star'} aria-pressed={t.starred} onclick={(e) => star(t, e)}>
        <Icon name="star" size={16} fill={t.starred ? 'currentColor' : 'none'} />
      </button>
      <div class="rowmenu">
        <button class="more" title="Actions" aria-label={`Actions for ${t.subject || '(no subject)'}`} aria-haspopup="menu" aria-expanded={rowMenu === t.id}
                onpointerdown={(e) => e.stopPropagation()}
                onclick={(e) => toggleRowMenu(t, e)}>
          <Icon name="moreV" size={16} />
        </button>
        {#if rowMenu === t.id}
          <!-- svelte-ignore a11y_no_static_element_interactions a11y_click_events_have_key_events -->
          <div class="selscrim" onpointerdown={(e) => e.stopPropagation()} onclick={(e) => { e.stopPropagation(); rowMenu = null; }}></div>
          <div class="menu rmenu" role="menu" style={rowMenuAt}>
            {#if role !== 'archive' && !isTrash}
              <button role="menuitem" onclick={(e) => { rowMenu = null; quick(t, 'archive', e); }}>Archive</button>
            {/if}
            {#if role === 'snoozed'}
              <button role="menuitem" onclick={(e) => { rowMenu = null; quick(t, 'unsnooze', e); }}>Unsnooze</button>
            {:else if !isTrash}
              <button role="menuitem" onclick={(e) => { e.stopPropagation(); rowMenu = null; ui.dialog = { type: 'snooze', ids: [t.id] }; }}>Snooze…</button>
            {/if}
            {#if !isTrash}
              <button role="menuitem" onclick={(e) => { rowMenu = null; quick(t, 'trash', e); }}>Trash</button>
            {/if}
            <button role="menuitem" onclick={(e) => { e.stopPropagation(); rowMenu = null; threadAction([t.id], t.unread ? 'read' : 'unread', { silent: true }).catch(() => {}); }}>
              {t.unread ? 'Mark read' : 'Mark unread'}
            </button>
          </div>
        {/if}
      </div>
    </div>
    </div>
  {/each}
  <div bind:this={sentinel} class="sentinel">
    {#if list.loading}<div class="spinner"></div>{/if}
  </div>
</div>

<style>
  /* One fixed-height header (the conversation's toolbar is the same height), whatever is selected. */
  .head {
    display: flex;
    align-items: center;
    gap: 4px;
    height: 52px;
    padding: 0 calc(var(--mail-pad) - 6px) 0 18px;
    flex: none;
    border-bottom: 1px solid var(--line);
  }
  .head .titles { margin-left: 6px; }
  .seg { display: inline-flex; background: var(--bg-sunken); border-radius: var(--r-sm); padding: 2px; flex: none; }
  .seg.off { visibility: hidden; }
  .seg button { border: 0; background: none; padding: 3px 10px; border-radius: var(--r-xs); cursor: pointer; font-size: 12px; color: var(--text-2); }
  .seg button.on { background: var(--bg-elev); color: var(--text); box-shadow: var(--shadow-sm); font-weight: 600; }
  .titles { flex: 1; min-width: 0; display: flex; align-items: baseline; gap: 8px; overflow: hidden; }
  h2 { font-size: 16px; font-weight: 650; letter-spacing: -0.01em; line-height: 1.2; margin: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex: none; max-width: 60%; }
  .qbtn { border: 0; background: none; padding: 0; font: inherit; color: inherit; cursor: pointer; }
  .qbtn:hover { color: var(--accent); }
  .bulk { display: flex; align-items: center; gap: 8px; flex: 1; min-width: 0; }
  .bulk .n { font-size: 12.5px; white-space: nowrap; color: var(--text-2); display: inline-flex; gap: 8px; align-items: baseline; }
  .bulk .acts { display: flex; align-items: center; gap: 2px; flex: 1; overflow-x: auto; scrollbar-width: none; }
  .bulk .acts::-webkit-scrollbar { display: none; }
  .notice { font-size: 12px; padding: 8px var(--mail-pad) 8px 18px; border-bottom: 1px dashed var(--line-strong); color: var(--text-3); font-style: italic; }
  .rows { flex: 1; }
  .sub { display: block; min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; font-size: 12px; color: var(--text-3); }
  .sub .sep { opacity: .5; margin: 0 6px; }
  /* A narrow list (beside the reading pane): the view's name keeps its room, its count gives way. */
  @container mail-list (max-width: 480px) {
    .titles { min-width: 0; }
    .titles .sub { display: none; }
    h2 { max-width: none; flex: 0 1 auto; }
    .seg button { padding: 3px 8px; }
  }
  /* Phones: the title, its count, All | Unread and both buttons on one line. */
  @media (max-width: 420px) {
    .head { gap: 4px; }
    .seg button { padding: 3px 7px; }
  }
  /* Too narrow for both: the folder's name wins over its count. */
  @media (max-width: 360px) {
    .titles .sub { display: none; }
    h2 { max-width: none; flex: 0 1 auto; }
  }
  .filters { display: flex; gap: 4px; padding: 8px var(--mail-pad) 8px 16px; overflow-x: auto; scrollbar-width: none; border-bottom: 1px solid var(--line); flex: none; }
  .filters button { flex: none; padding: 3px 12px; border-radius: var(--r-sm); color: var(--text-2); font-size: 12.5px; border: 1px solid var(--line); white-space: nowrap; }
  .filters button:hover { background: var(--bg-hover); color: var(--text); }
  .filters button.on { background: var(--accent-soft); border-color: color-mix(in srgb, var(--accent) 45%, transparent); color: var(--text); }
  /* The inbox tabs use the level-line idiom: no fill, no box; the one you are on has the label in ink and a 2px level rule under it. */
  .filters.tabs { gap: 2px; padding-top: 0; padding-bottom: 0; }
  .tabs button { padding: 0 12px; height: 38px; border: 0; border-radius: var(--r-xs) var(--r-xs) 0 0; background: none; font-size: 13px; color: var(--text-2); }
  .tabs button:hover { background: var(--bg-hover); color: var(--text); }
  .tabs button.on, .tabs button.on:hover { background: none; color: var(--text); font-weight: 600; box-shadow: inset 0 calc(-1 * var(--level-w)) 0 var(--level); }
  .tabs .n { margin-left: 6px; font: 600 11.5px var(--font-num); font-variant-numeric: tabular-nums; color: var(--accent); }
  .parcels { display: flex; gap: 6px; padding: 8px var(--mail-pad) 8px 16px; overflow-x: auto; scrollbar-width: none; border-bottom: 1px solid var(--line); }
  .parcel { flex: 0 0 auto; white-space: nowrap; display: inline-flex; align-items: center; gap: 6px; max-width: 260px; height: 24px; padding: 0 10px; border-radius: var(--r-sm);
    background: var(--bg-sunken); color: var(--text-2) !important; text-decoration: none; font-size: 12px; }
  .parcel:hover { background: var(--bg-hover); color: var(--text) !important; }
  .parcel :global(svg) { flex: none; color: var(--text-3); }
  /* A chip never squeezes its words: a long name ends in an ellipsis, the strip scrolls. */
  .pname { color: var(--text); font-weight: 550; flex: none; max-width: 180px; }
  .pwhen { white-space: nowrap; font-variant-numeric: tabular-nums; }
  .parcel.pk-out_for_delivery .pwhen, .parcel.pk-ready_for_pickup .pwhen { color: var(--accent-ink); font-weight: 600; }
  .parcel.pk-exception .pwhen, .parcel.pk-exception :global(svg) { color: var(--warn); }
  .parcel.more { font-weight: 600; }
  .group {
    position: sticky; top: 0; z-index: 3; padding: 12px var(--mail-pad) 5px 18px; background-color: var(--pane);
    border-bottom: 1px solid var(--line); font-size: 12.5px;
  }
  .nudges { padding: 10px var(--mail-pad) 2px 16px; display: grid; gap: 6px; }
  .nudge {
    display: flex; align-items: center; gap: 10px; padding: 8px 6px 8px 12px; border-radius: var(--radius);
    border: 1px solid var(--accent); background: var(--accent-soft);
  }
  .nudge > :global(svg) { color: var(--accent-ink); flex: none; }
  .ntext { flex: 1; min-width: 0; display: grid; gap: 1px; border: 0; background: none; text-align: left; cursor: pointer; color: var(--text); padding: 0; }
  .ntext .ledger { color: var(--accent-ink); font-size: 11.5px; }
  .nsub { font-weight: 600; font-size: 13.5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .nto { font-size: 12px; color: var(--text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .fup { flex: none; display: inline-flex; align-items: center; gap: 3px; font-size: 11.5px; color: var(--text-3); }
  .fup.hot { color: var(--accent-ink); font-weight: 600; }
  .cleared { font-size: 14px; color: var(--text-2); margin: 0 0 4px; }
  .swipe-wrap { position: relative; overflow: hidden; }
  .reveal {
    position: absolute; top: 0; bottom: 0; display: none; align-items: center; gap: 8px; padding: 0 24px;
    font-weight: 600; font-size: 12.5px; color: var(--text-2);
  }
  .reveal.right { left: 0; right: 0; background: var(--ok-soft); color: var(--ok); }
  .reveal.left { left: 0; right: 0; justify-content: flex-end; background: var(--accent-soft); color: var(--accent-ink); }
  .swipe-wrap:global([data-swipe='right']) .reveal.right, .swipe-wrap:global([data-swipe='left']) .reveal.left { display: flex; }
  .swipe-wrap:global([data-armed='1']) .reveal { filter: saturate(1.6); font-size: 13.5px; }
  /* A conversation: picture, sender, subject and preview, then what's on it and when. Two lines in a
     narrow list (reading pane, phones); one line, like a wide inbox, when the list has the room. */
  .rows { container-type: inline-size; }
  .row {
    background-color: var(--pane);
    touch-action: pan-y;
    position: relative;
    display: flex;
    align-items: flex-start;
    gap: 12px;
    padding: calc(var(--row-pad) + 2px) 8px calc(var(--row-pad) + 2px) 16px;
    border-bottom: 1px solid var(--line);
    transition: background .1s;
  }
  .row:hover { background: color-mix(in srgb, var(--text) 3.5%, var(--pane)); }
  /* The open conversation: a tint, and the level line on its left edge. */
  .row.open { background: var(--bg-selected); box-shadow: inset var(--level-w) 0 0 var(--level); }
  .row.checked { background: color-mix(in srgb, var(--accent) 12%, var(--pane)); }
  .row.focus { box-shadow: inset 0 0 0 1px var(--line-strong); }
  .row.open.focus { box-shadow: inset var(--level-w) 0 0 var(--level), inset 0 0 0 1px var(--line-strong); }
  .hit { position: absolute; inset: 0; border: 0; background: transparent; cursor: pointer; z-index: 0; padding: 0; }
  .hit:focus-visible { outline-offset: -2px; }
  /* The picture; the select box takes its place on hover, and stays while anything is picked. */
  .pick { position: relative; z-index: 1; flex: none; display: grid; place-items: center; width: 34px; height: 34px; }
  .pick :global(.avatar) { transition: opacity .12s; }
  .sel {
    position: absolute; inset: 0; margin: auto; width: 17px; height: 17px; accent-color: var(--accent); cursor: pointer;
    opacity: 0; transition: opacity .12s;
  }
  .row:hover .sel, .row.checked .sel, .sel:focus-visible, .selecting-rows .sel { opacity: 1; }
  .row:hover .pick :global(.avatar), .row.checked .pick :global(.avatar), .selecting-rows .pick :global(.avatar),
  .pick:has(.sel:focus-visible) :global(.avatar) { opacity: 0; }
  .content {
    flex: 1; min-width: 0; pointer-events: none;
    display: grid; grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: 'who meta' 'line2 line2' 'chips chips';
    column-gap: 8px; align-items: center;
  }
  .who { grid-area: who; display: flex; align-items: center; gap: 6px; min-width: 0; color: var(--text-2); font-size: 13.5px; }
  .whoname { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .unread .who { color: var(--text); font-weight: 650; }
  .dot { display: none; flex: none; width: 7px; height: 7px; border-radius: 50%; background: var(--accent); }
  .unread .dot { display: block; }
  .cnt { flex: none; color: var(--text-3); font-weight: 500; font-size: 11.5px; }
  .meta { grid-area: meta; display: flex; align-items: center; gap: 6px; justify-content: flex-end; min-width: 0; }
  .date { flex: none; font-size: 12px; color: var(--text-3); min-width: 3.4em; text-align: right; }
  .unread .date { color: var(--text); font-weight: 650; }
  .pkg { flex: none; display: inline-flex; align-items: center; gap: 3px; font-size: 11.5px; font-variant-numeric: tabular-nums; color: var(--text-3); white-space: nowrap; }
  .pkg.pk-out_for_delivery, .pkg.pk-ready_for_pickup { color: var(--accent-ink); font-weight: 600; }
  .pkg.pk-exception { color: var(--warn); font-weight: 600; }
  .pkg.pk-delivered { color: var(--ok); }
  @media (max-width: 560px) { .pkg { display: none; } }
  /* Phones: the strip scrolls sideways and fades at its right edge instead of ending mid-word. */
  @media (max-width: 760px) {
    /* Room under the last row, so it scrolls clear of the compose button. */
    .rows { padding-bottom: calc(88px + env(safe-area-inset-bottom, 0px)); }
    .parcels {
      padding-right: 32px; scroll-padding-right: 32px; -webkit-overflow-scrolling: touch;
      mask-image: linear-gradient(to right, #000 calc(100% - 32px), transparent);
      -webkit-mask-image: linear-gradient(to right, #000 calc(100% - 32px), transparent);
    }
  }
  /* Narrow phones: the date gets the room; star and menu are one tap away in the open conversation. */
  @media (max-width: 420px) {
    .star, .rowmenu { display: none; }
    .row { padding-right: 16px; }
    .date { min-width: 0; white-space: nowrap; }
  }
  .sublink { color: var(--accent-ink); text-decoration: none; }
  .sublink:hover { text-decoration: underline; }
  .snz { flex: none; display: inline-flex; align-items: center; gap: 3px; font-size: 11.5px; color: var(--accent-ink); }
  .line2 { grid-area: line2; margin-top: 3px; display: flex; gap: 8px; min-width: 0; font-size: 13.5px; }
  .subject { color: var(--text-2); flex: none; max-width: 72%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .unread .subject { color: var(--text); font-weight: 600; }
  .otp {
    pointer-events: auto; position: relative; z-index: 1; flex: none; display: inline-flex; align-items: center; gap: 4px;
    margin: -2px 0; padding: 1px 8px; border: 1px solid var(--line); border-radius: var(--r-sm); background: var(--pane);
    color: var(--text); font: 600 12px var(--mono); letter-spacing: .06em; cursor: pointer;
  }
  .otp:hover { border-color: var(--accent); color: var(--accent-ink); }
  .snippet { color: var(--text-3); flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  mark { background: color-mix(in srgb, var(--accent) 22%, transparent); color: inherit; border-radius: var(--r-xs); padding: 0 1px; }
  .chips { grid-area: chips; display: flex; flex-wrap: wrap; gap: 4px; margin-top: 6px; }
  .chip.label { background: color-mix(in srgb, var(--c) 18%, transparent); color: color-mix(in srgb, var(--c) 70%, var(--text)); }
  .risk { display: inline-grid; place-items: center; }
  .risk.high { color: var(--danger); }
  .risk.medium { color: var(--warn); }
  .clip { display: inline-grid; place-items: center; }
  .star {
    position: relative; z-index: 1; flex: none; border: 0; background: none; padding: 4px; margin-top: -2px; cursor: pointer;
    color: var(--text-3); border-radius: var(--r-sm); display: grid; place-items: center; opacity: .5;
  }
  .row:hover .star, .star.on { opacity: 1; }
  .rowmenu { opacity: .5; transition: opacity .12s; }
  .row:hover .rowmenu, .rowmenu:has([aria-expanded='true']) { opacity: 1; }
  @media (hover: none) { .rowmenu { opacity: 1; } }
  .star:hover { color: var(--text-2); }
  .star.on { color: var(--star); }
  .rowmenu { flex: none; margin: -1px 0 0 -10px; }
  .more {
    position: relative; z-index: 1;
    border: 0; background: none; padding: 3px 1px; margin: 0; cursor: pointer; color: var(--text-3);
    border-radius: var(--r-sm); display: grid; place-items: center;
  }
  .more:hover, .more[aria-expanded='true'] { background: var(--bg-hover); color: var(--text); }
  .menu.rmenu { position: fixed; top: auto; z-index: 41; }
  /* Room for one line per conversation: sender | subject – preview | marks and time. */
  @container (min-width: 720px) {
    .row { align-items: center; padding-top: calc(var(--row-pad) + 1px); padding-bottom: calc(var(--row-pad) + 1px); }
    .pick { width: 30px; height: 30px; }
    .pick :global(.avatar) { width: 30px !important; height: 30px !important; font-size: 11.5px !important; }
    .content { grid-template-columns: clamp(140px, 22%, 220px) minmax(0, 1fr) auto; grid-template-areas: 'who line2 meta' '. chips .'; column-gap: 16px; }
    .line2 { margin-top: 0; gap: 0; }
    .subject { max-width: 60%; }
    .subject + .snippet:not(:empty)::before { content: '–\00a0'; margin-left: 6px; }
    .line2 .otp { margin-left: 8px; }
    .chips { margin-top: 4px; }
    .star, .rowmenu { margin-top: 0; }
  }
  .skel-row { pointer-events: none; }
  .skel-row .content { display: block; }
  .skel-row .line1, .skel-row .line2 { display: flex; gap: 10px; margin: 4px 0; }
  .state { padding: 56px 24px; text-align: center; color: var(--text-2); }
  .state .big { font-size: 26px; margin: 0 0 6px; color: var(--text-2); }
  .state.error { color: var(--danger); }
  .stamp {
    display: inline-block; margin: 6px 0 18px; padding: 8px 18px; font-size: 30px; color: var(--accent);
    border: 3px double var(--accent); border-radius: var(--r-sm); transform: rotate(-9deg); animation: stamp .5s var(--ease) both;
  }
  .sentinel { height: 60px; display: grid; place-items: center; }
  .selbox { position: relative; display: flex; align-items: center; gap: 0; flex: none; margin-right: 4px; }
  .selbox input { accent-color: var(--accent); width: 15px; height: 15px; margin: 0; }
  .selmenu { border: 0; background: none; color: var(--text-3); cursor: pointer; display: grid; place-items: center; width: 18px; height: 22px; border-radius: var(--r-sm); padding: 0; }
  .selmenu:hover { background: var(--bg-hover); color: var(--text); }
  .selbox input:disabled, .selmenu:disabled { opacity: .35; cursor: default; }
  .selscrim { position: fixed; inset: 0; z-index: 40; }
  .menu {
    position: absolute; top: calc(100% + 4px); left: 0; z-index: 41; min-width: 140px; display: grid; padding: 4px;
    background: var(--bg-elev); border: var(--card-border); border-radius: var(--r-md); box-shadow: var(--shadow-lg); animation: rise .12s var(--ease);
  }
  .menu button { border: 0; background: none; text-align: left; padding: 6px 10px; border-radius: var(--radius-sm); cursor: pointer; color: var(--text); font-size: 13px; }
  .menu button:hover { background: var(--bg-hover); }
  .linkish { border: 0; background: none; padding: 0; color: var(--accent-ink); font-weight: 600; cursor: pointer; font-size: inherit; }
  .linkish:hover { text-decoration: underline; }
  .refresh .ricon { display: grid; place-items: center; }
  .refresh.spin .ricon { animation: kern-spin .7s linear infinite; }
  .refresh.done { color: var(--ok); }
  .refresh.done .ricon { animation: kern-pop .38s var(--ease); }
  .refresh:disabled { opacity: 1; cursor: progress; }
  @keyframes kern-spin { to { transform: rotate(360deg); } }
  @keyframes kern-pop { 0% { transform: scale(.4) rotate(-40deg); opacity: 0; } 70% { transform: scale(1.18); opacity: 1; } 100% { transform: scale(1); } }
  @media (prefers-reduced-motion: reduce) { .refresh.spin .ricon, .refresh.done .ricon { animation: none; } }
</style>

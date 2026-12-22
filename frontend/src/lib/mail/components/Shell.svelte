<script>
  // @ts-nocheck: plain JavaScript (ported from Manifest).
  import { onDestroy, onMount, untrack } from 'svelte';
  import { navigate, route } from '../router.svelte.js';
  import {
    current, folderByRole, info, list, listView, net, openMailSearch, loadAccountPrefs, loadAgenda, loadFolders, loadPackages, loadScheduled, loadInfo, loadThread, loadThreads, mailbox, prefs,
    READING_MIN, threadAction, ui, unreadInbox,
  } from '../state.svelte.js';
  import { startLive, stopLive, updateTitle } from '../live.js';
  import { installShortcuts } from '../shortcuts.js';
  import { closeCompose, openCompose, openReply, saveDraft } from '../compose.svelte.js';
  import ThreadList from './ThreadList.svelte';
  import ThreadView from './ThreadView.svelte';
  import Composer from './Composer.svelte';
  import Dialogs from './Dialogs.svelte';
  import SenderCard from './SenderCard.svelte';
  import AttachmentViewer from './AttachmentViewer.svelte';
  import BlocklistPage from '../pages/BlocklistPage.svelte';
  import PackagesPage from '../pages/PackagesPage.svelte';
  import ScheduledPage from '../pages/ScheduledPage.svelte';
  import FilesPage from '../pages/FilesPage.svelte';
  import StatsPage from '../pages/StatsPage.svelte';
  import ContactsPage from '../pages/ContactsPage.svelte';
  import AiChat from '../pages/AiChat.svelte';
  import { loadTemplates } from '../templates.svelte.js';
  import Icon from './Icon.svelte';
  import TabCorner from '#lib/components/TabCorner.svelte';
  import AppSwitcher from '#lib/components/AppSwitcher.svelte';
  import { prefs as kernPrefs } from '#lib/state/prefs.svelte.ts';
  import { ui as kernUi } from '#lib/state/ui.svelte.ts';
  import { searchFromBox } from '#lib/state/searchOrigin.ts';
  import { modKey } from '#lib/util.ts';

  // The mail area's own width (Kern's sidebar and panels take the rest).
  let width = $state(typeof innerWidth === 'number' ? innerWidth : 1200);
  const wide = $derived(width >= 860);
  // The rounded, inset panel needs a little room; phones get the full width.
  const inset = $derived(width >= 600);
  // Kern's sidebar (with its Compose button) is on screen: not a phone drawer, not hidden.
  let windowWidth = $state(typeof innerWidth === 'number' ? innerWidth : 1200);
  const sideShown = $derived(windowWidth > 760 && kernPrefs.sidebarOpen && !kernUi.focusMode);
  const reading = $derived(width >= READING_MIN && prefs.readingPane);
  const showList = $derived(route.page === 'mail' && (reading ? true : !route.threadId));
  const showThread = $derived(route.page === 'mail' && !!route.threadId);

  onMount(async () => {
    await Promise.all([loadInfo().catch(() => {}), loadFolders().catch(() => {}), loadAgenda(), loadAccountPrefs(), loadPackages(), loadScheduled(), loadTemplates()]);
    startLive();
  });
  onDestroy(stopLive);

  // Reload the list when the view changes. Inbox and the other system folders
  // load right away (the server knows them by role); custom folders and labels
  // wait for the folder list (usually already here from this device's copy).
  const listReady = $derived(route.page === 'mail' && (route.view === 'search' || !!listView()));
  $effect(() => {
    const key = route.page + '|' + route.view + '|' + route.q;
    if (listReady) {
      void key;
      untrack(() => loadThreads());
    }
  });

  // Load the open conversation.
  $effect(() => {
    const id = route.page === 'mail' ? route.threadId : null;
    untrack(() => {
      if (id) loadThread(id);
      else {
        current.thread = null;
        current.messages = [];
      }
    });
  });

  $effect(() => {
    void unreadInbox();
    updateTitle();
  });

  function focused() {
    if (list.focusIndex >= 0 && list.threads[list.focusIndex]) return list.threads[list.focusIndex];
    return null;
  }
  function targets() {
    if (list.selected.size) return [...list.selected];
    if (route.threadId) return [route.threadId];
    const f = focused();
    return f ? [f.id] : [];
  }
  function moveFocus(delta) {
    if (!list.threads.length) return;
    if (route.threadId) {
      const idx = list.threads.findIndex((t) => t.id === route.threadId);
      const next = list.threads[Math.max(0, Math.min(list.threads.length - 1, (idx < 0 ? 0 : idx) + delta))];
      if (next) {
        list.focusIndex = list.threads.indexOf(next);
        navigate({ threadId: next.id });
      }
      return;
    }
    list.focusIndex = Math.max(0, Math.min(list.threads.length - 1, list.focusIndex + delta));
    document.querySelector(`[data-thread-row="${list.threads[list.focusIndex].id}"]`)?.scrollIntoView({ block: 'nearest' });
  }
  function lastMessage() {
    if (!current.thread || current.thread.id !== route.threadId) return null;
    const m = current.messages;
    return m.length ? m[m.length - 1] : null;
  }

  const go = {
    'g i': () => navigate({ page: 'mail', view: 'inbox', threadId: null }),
    'g s': () => navigate({ page: 'mail', view: 'starred', threadId: null }),
    'g a': () => navigate({ page: 'mail', view: 'all', threadId: null }),
    'g d': () => navigate({ page: 'mail', view: folderByRole('drafts') ? 'drafts' : 'inbox', threadId: null }),
    'g p': () => navigate({ page: 'packages' }),
    'g f': () => navigate({ page: 'files' }),
    'g t': () => navigate({ page: 'stats' }),
    'g c': () => navigate({ page: 'contacts' }),
    'g z': () => navigate({ page: 'mail', view: folderByRole('snoozed') ? 'snoozed' : 'inbox', threadId: null }),
  };

  function handle(key) {
    if (ui.viewer || ui.search.open) return false;
    if (key === 'escape') {
      if (ui.senderCard) ui.senderCard = null;
      else if (ui.dialog) ui.dialog = null;
      else if (ui.composers.some((c) => !c.minimized)) {
        const c = ui.composers.findLast((c) => !c.minimized);
        closeCompose(c);
      } else if (route.threadId && !reading) navigate({ threadId: null });
      else if (list.selected.size) list.selected = new Set();
      return;
    }
    if (ui.dialog) return false;
    if (go[key]) return go[key]();
    if (key === '?') return (ui.dialog = { type: 'help' });
    if (key === 'c') return openCompose();
    if (key === '/') return openMailSearch();
    if (route.page !== 'mail') return false;
    switch (key) {
      case 'j': return moveFocus(1);
      case 'k': return moveFocus(-1);
      case 'o':
      case 'Enter': {
        if (route.threadId) {
          dispatchEvent(new CustomEvent('kern-mail:thread-key', { detail: 'toggle' }));
          return;
        }
        const f = focused();
        if (f) navigate({ threadId: f.id });
        return;
      }
      case 'n':
      case 'p':
        if (!route.threadId) return false;
        dispatchEvent(new CustomEvent('kern-mail:thread-key', { detail: key === 'n' ? 'next' : 'prev' }));
        return;
      case 'u': return navigate({ threadId: null });
      case 'x': {
        const f = focused() || (route.threadId && { id: route.threadId });
        if (!f) return;
        const s = new Set(list.selected);
        s.has(f.id) ? s.delete(f.id) : s.add(f.id);
        list.selected = s;
        return;
      }
      case 'e': return threadAction(targets(), 'archive').catch(() => {});
      case '#': return threadAction(targets(), 'trash').catch(() => {});
      case '!': {
        const ids = targets();
        if (ids.length) ui.dialog = { type: 'spam', ids };
        return;
      }
      case 's': {
        const ids = targets();
        if (!ids.length) return;
        const t = list.threads.find((x) => x.id === ids[0]) || current.thread;
        return threadAction(ids, t?.starred ? 'unstar' : 'star', { silent: true }).catch(() => {});
      }
      case 'shift+i': return threadAction(targets(), 'read', { silent: true }).catch(() => {});
      case 'shift+u': return threadAction(targets(), 'unread').catch(() => {});
      case 'v': {
        const ids = targets();
        if (ids.length) ui.dialog = { type: 'move', ids };
        return;
      }
      case 'l': {
        const ids = targets();
        if (ids.length) ui.dialog = { type: 'label', ids };
        return;
      }
      case 'r':
      case 'a':
      case 'f': {
        const m = lastMessage();
        if (m && route.threadId) openReply(m, key === 'r' ? 'reply' : key === 'a' ? 'reply_all' : 'forward');
        return;
      }
      case 'm': {
        const ids = targets();
        if (!ids.length) return;
        const t = list.threads.find((x) => x.id === ids[0]) || current.thread;
        return threadAction(ids, t?.muted ? 'unmute' : 'mute').catch(() => {});
      }
      case 'b': {
        const ids = targets();
        if (ids.length) ui.dialog = { type: 'snooze', ids };
        return;
      }
      case 't': {
        const ids = targets();
        if (!ids.length) return;
        const th = list.threads.find((x) => x.id === ids[0]) || current.thread;
        ui.dialog = { type: 'task', threadId: ids[0], subject: th?.subject || '' };
        return;
      }
      default:
        return false;
    }
  }

  let uninstall;
  // Leaving the tab (switching apps on a phone, closing a laptop lid):
  // push unsaved drafts to the server right away.
  function onVisibility() {
    if (document.visibilityState !== 'hidden') return;
    for (const c of ui.composers) {
      if (c.dirty && c.status === 'editing') saveDraft(c, { toServer: true });
    }
  }

  // Don't lose a message that hasn't reached the server yet.
  function onBeforeUnload(e) {
    if (ui.composers.some((c) => c.dirty || c.saving || c.status === 'sending')) {
      e.preventDefault();
      e.returnValue = '';
    }
  }
  onMount(() => {
    uninstall = installShortcuts(handle);
    window.addEventListener('beforeunload', onBeforeUnload);
    document.addEventListener('visibilitychange', onVisibility);
  });
  onDestroy(() => {
    uninstall?.();
    window.removeEventListener('beforeunload', onBeforeUnload);
    document.removeEventListener('visibilitychange', onVisibility);
  });

  const workerBad = $derived(['offline', 'error', 'unconfigured'].includes(info.worker?.state));
</script>

<div class="shell" class:wide class:inset class:reading bind:clientWidth={width}>
  <!-- The top bar: one wide search field over the mail, help and settings on the right. -->
  <header class="topbar">
    {#if kernPrefs.tabs.length <= 1}<TabCorner location={false} plus={false} />{/if}
    <button class="searchpill" onclick={(e) => { searchFromBox(e); openMailSearch(route.view === 'search' ? route.q : ''); }}>
      <Icon name="search" size={16} />
      <span class="ph truncate">{route.view === 'search' && route.q ? route.q : 'Search mail'}</span>
      <kbd class="kbd">{modKey} K</kbd>
    </button>
    <span class="grow"></span>
    <button class="icon-btn help" title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts" onclick={() => (ui.dialog = { type: 'help' })}><Icon name="help" size={17} /></button>
    <a class="icon-btn" href="/settings?s=mail" title="Mail settings" aria-label="Mail settings"><Icon name="settings" size={17} /></a>
    <AppSwitcher inBar />
  </header>
  <div class="panel">
  <div class="main">
    {#if route.page === 'mail'}
      <div class="panes">
        {#if showList}
          <section class="list-pane" aria-label="Conversations"><ThreadList {wide} /></section>
        {/if}
        {#if showThread}
          <section class="thread-pane" aria-label="Conversation"><ThreadView {reading} /></section>
        {:else if reading}
          <section class="thread-pane empty">
            <div class="empty-state">
              <div class="seal" aria-hidden="true"><Icon name="mailOpen" size={40} stroke={1.3} /></div>
              <p class="display big">Nothing open</p>
              <p class="faint">Pick a conversation, or press <span class="kbd">j</span> <span class="kbd">k</span> to move and <span class="kbd">?</span> for every shortcut.</p>
            </div>
          </section>
        {/if}
      </div>
    {:else if route.page === 'blocklist'}
      <BlocklistPage />
    {:else if route.page === 'packages'}
      <PackagesPage />
    {:else if route.page === 'scheduled'}
      <ScheduledPage />
    {:else if route.page === 'files'}
      <FilesPage />
    {:else if route.page === 'stats'}
      <StatsPage />
    {:else if route.page === 'contacts'}
      <ContactsPage />
    {:else if route.page === 'ai'}
      <AiChat />
    {/if}
  </div>
  </div>
  <!-- Connection trouble floats over the bottom instead of pushing the list down. -->
  {#if !net.online || !net.live || workerBad}
    <div class="status-pill" role="status">
      {#if !net.online}
        You're offline. Mail will catch up when you're back.
      {:else if !net.live}
        <span class="spinner tiny"></span> Reconnecting…
      {:else if info.worker.state === 'unconfigured'}
        Your mail account isn't connected. <a href="/settings?s=mail">Settings → Mail</a>
      {:else if info.worker.state === 'error'}
        Can't reach the mail server. Retrying…
      {:else}
        The mail service isn't running, so new mail won't arrive.
      {/if}
    </div>
  {/if}
</div>

<!-- The floating Compose button, when the sidebar's own isn't on screen (phones, or the sidebar hidden). -->
<svelte:window bind:innerWidth={windowWidth} />
{#if !sideShown && route.page === 'mail' && !route.threadId && !ui.composers.some((c) => !c.minimized)}
  <button class="fab" aria-label="Compose" onclick={() => openCompose()}><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16zM14 6l4 4" /></svg></button>
{/if}
<div class="composers">
  {#each ui.composers.filter((c) => !(c.docked && route.page === 'mail' && route.threadId === c.threadId && current.thread?.id === c.threadId)) as c (c.key)}
    <Composer {c} {wide} />
  {/each}
</div>
<Dialogs />
<SenderCard />
<AttachmentViewer />

<style>
  /* The mail sits on the sidebar's color, in one rounded panel under the search bar. */
  .shell {
    height: 100%;
    display: flex;
    flex-direction: column;
    position: relative;
    overflow: hidden; /* the folder drawer slides in from here, not over Kern's sidebar */
    background: var(--bg-side);
  }
  .topbar {
    flex: none; display: flex; align-items: center; gap: 4px;
    height: 56px; padding: 0 12px 0 10px;
  }
  .topbar :global(.corner) { flex: none; margin-right: 4px; }
  .searchpill {
    flex: 0 1 720px; min-width: 0; display: flex; align-items: center; gap: 10px;
    height: 36px; padding: 0 10px 0 12px; border-radius: var(--r-sm); cursor: text; text-align: left;
    background: var(--bg); color: var(--text-3); border: 1px solid var(--field-border);
    transition: border-color .12s;
  }
  .searchpill:hover { color: var(--text-2); border-color: var(--accent); }
  .searchpill .ph { flex: 1; font-size: 13.5px; }
  .searchpill .kbd { background: transparent; border: 0; padding: 0; }
  .grow { flex: 1; }
  .topbar .icon-btn { width: 36px; height: 36px; border-radius: var(--r-sm); color: var(--text-2); }
  .topbar a.icon-btn { display: inline-grid; place-items: center; }
  .topbar .icon-btn:hover { background: var(--bg-hover); color: var(--text); }
  .panel {
    flex: 1; min-height: 0; display: flex;
    margin: 0 10px 10px 10px; border-radius: var(--pane-radius); overflow: hidden;
    background: var(--pane); border: 1px solid var(--pane-border);
  }
  /* Phones and narrow windows: the panel fills the width, as before. */
  .shell:not(.inset) .topbar { height: 52px; padding: 0 12px; gap: 8px; }
  /* The menu button (drawn by TabCorner) is a 40px touch target, clear of the search field. */
  .shell:not(.inset) .topbar :global(.corner) { margin-right: 0; }
  .shell:not(.inset) .topbar :global(.corner .icon-btn.mobile-only) { width: 40px; height: 40px; flex: none; }
  .shell:not(.inset) .topbar .icon-btn { width: 40px; height: 40px; }
  .shell:not(.inset) .panel { margin: 0; border-radius: 0; border-width: 1px 0 0; }
  /* No keyboard to speak of on a phone. */
  .shell:not(.inset) .searchpill .kbd, .shell:not(.inset) .help { display: none; }
  .main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    height: 100%;
  }
  .panes {
    flex: 1;
    min-height: 0;
    display: flex;
  }
  .list-pane {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    container: mail-list / inline-size;
  }
  .reading .list-pane {
    flex: 0 0 var(--list-w);
    border-right: 1px solid var(--line);
  }
  .thread-pane {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
  }
  .status-pill {
    position: absolute; left: 50%; bottom: 16px; transform: translateX(-50%); z-index: 45;
    display: flex; align-items: center; gap: 8px; max-width: calc(100% - 32px);
    padding: 7px 14px; border-radius: var(--r-sm); font-size: 12.5px; color: var(--text-2);
    background: var(--bg-elev); border: 1px solid var(--line-strong); box-shadow: var(--shadow-lg);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; pointer-events: auto; animation: rise .2s var(--ease);
  }
  .status-pill a { color: var(--accent); }
  .spinner.tiny { width: 12px; height: 12px; border-width: 1.5px; }
  .thread-pane.empty {
    background: var(--pane);
    display: grid;
    place-items: center;
  }
  .empty-state {
    text-align: center;
    color: var(--text-3);
  }
  .empty-state { max-width: 320px; }
  .seal { color: var(--text-3); opacity: .7; display: inline-block; margin-bottom: 8px; }
  .empty-state p { margin: 6px 0; }
  .empty-state .big { font-size: 17px; color: var(--text-2); }
  .composers {
    position: fixed;
    right: 16px;
    bottom: 0;
    display: flex;
    align-items: flex-end;
    gap: 12px;
    z-index: 50;
    pointer-events: none;
  }
  .fab {
    position: fixed;
    right: max(16px, env(safe-area-inset-right, 0px));
    bottom: calc(16px + env(safe-area-inset-bottom, 0px));
    width: 56px;
    height: 56px;
    border-radius: var(--r-lg);
    border: var(--cta-border);
    background: var(--cta-bg);
    color: var(--cta-text);
    box-shadow: var(--cta-shadow), var(--shadow-lg);
    display: grid;
    place-items: center;
    z-index: 40;
    cursor: pointer;
  }
  @media (max-width: 1023px) {
    .composers { right: 0; left: 0; }
  }
</style>

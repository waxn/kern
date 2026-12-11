// @ts-nocheck: plain JavaScript (ported from Manifest); covered by its unit tests, not by svelte-check.
// Live updates from /api/mail/changes. While the page is visible the request is
// held open by the server (?wait=20) until something happens, so new mail shows
// up within a fraction of a second; in the background it checks every 30 s.

import { api } from './api.svelte.js';
import { account, loadInfo, net, noteChecked, prefs, scheduleRefresh, syncProgress, threadAction, toast } from './state.svelte.js';

const PACKAGE_NEWS = {
  out_for_delivery: 'A package is out for delivery.',
  delivered: 'A package was delivered.',
  ready_for_pickup: 'A package is ready to pick up.',
  exception: 'A package needs attention. Check with the carrier.',
};
import { navigate, route } from './router.svelte.js';

let timer = null;
let infoTimer = null;
let last = null;
let running = false;
let failures = 0;

function notify(kind, data) {
  const pkg = kind === 'package' && PACKAGE_NEWS[data.status];
  if (!((kind === 'message' && data.new) || kind === 'snooze_wake' || kind === 'nudge' || pkg)) return;
  if (!prefs.notifications || !('Notification' in window) || Notification.permission !== 'granted') return;
  if (document.visibilityState === 'visible') return;
  try {
    // Deliberately generic: no sender or subject on the lock screen.
    const n = pkg
      ? new Notification('Package update', { body: pkg, tag: 'kern-mail-package' })
      : kind === 'nudge'
      ? new Notification('No reply yet', { body: 'A conversation you were waiting on has had no reply.', tag: 'kern-mail-nudge' })
      : kind === 'snooze_wake'
      ? new Notification('Snoozed mail is back', { body: 'A conversation you snoozed is back in your Inbox.', tag: 'kern-mail-snooze' })
      : new Notification('New mail', { body: 'You have new mail in Kern.', tag: 'kern-mail-new', silent: false });
    n.onclick = () => window.focus();
  } catch {
    /* notifications unavailable */
  }
}

function handle(data) {
    const kind = data.kind;
    if (kind === 'checked') {
      noteChecked();
      return;
    }
    if (kind === 'sync_progress' && data.folder) {
      syncProgress[data.folder] = { done: data.done, total: data.total };
    }
    if (kind === 'folder_synced' && data.folder) delete syncProgress[data.folder];
    if (kind === 'op_failed') {
      // A send that failed is not "undone": the draft is kept (marked failed) to check and send again.
      const send = data.op === 'send';
      toast(send ? (data.error || "A message couldn't be sent. It is kept in Drafts.") : "A change couldn't be saved to your mail server, so it was undone.", {
        kind: 'error',
        timeout: 12000,
        action: { label: 'Review', run: () => navigate({ page: 'settings' }) },
      });
    }
    if (kind === 'nudge') {
      toast('Nobody has replied yet. Time to follow up?', {
        timeout: 12000,
        action: data.thread ? { label: 'Open', run: () => navigate({ page: 'mail', view: 'all', threadId: data.thread }) } : null,
      });
    }
    if (kind === 'snooze_wake' && data.thread) {
      toast(data.reason === 'reply' ? 'New reply in a snoozed conversation. It\'s back in your Inbox.' : 'A snoozed conversation is back in your Inbox.', {
        timeout: 12000,
        action: { label: 'Open', run: () => navigate({ page: 'mail', view: 'inbox', threadId: data.thread }) },
      });
    }
    if (kind === 'package' && PACKAGE_NEWS[data.status]) {
      toast(PACKAGE_NEWS[data.status], {
        kind: data.status === 'exception' ? 'error' : 'info',
        timeout: 10000,
        action: { label: 'Packages', run: () => navigate({ page: 'packages' }) },
      });
    }
    if (kind === 'draft' && data.status === 'sent' && data.scheduled) {
      toast('Your scheduled message was sent.', { timeout: 6000 });
    }
    if (kind === 'draft' && data.status === 'failed') {
      toast('Sending failed. Your message is back in Drafts.', { kind: 'error', timeout: 10000 });
    }
    const touchesThread = route.threadId && (data.thread === route.threadId || (data.threads || []).includes(route.threadId));
    scheduleRefresh({ thread: touchesThread || kind === 'sent' });
    markReadIfWatching(kind, data);
    notify(kind, data);
}

// A new message arrives in the conversation you have open and are looking at: it is read the moment it
// lands, as if you had opened it (the same "mark as read" setting applies). Not when the tab is hidden,
// or when you chose to mark mail read yourself.
function markReadIfWatching(kind, data) {
  if (kind !== 'message' || !data.new || !data.thread) return;
  const id = data.thread;
  if (route.threadId !== id || document.visibilityState !== 'visible') return;
  if (account.mark_read === 'manual') return;
  const mark = () => {
    if (route.threadId === id && document.visibilityState === 'visible') threadAction([id], 'read', { silent: true }).catch(() => {});
  };
  if (account.mark_read === 'delay') setTimeout(mark, 2000);
  else mark();
}


let generation = 0;

async function poll() {
  if (!running) return;
  const gen = generation;
  const visible = document.visibilityState === 'visible';
  try {
    const r = await api.get('/changes', last === null ? {} : { since: last, wait: visible ? 20 : undefined });
    if (gen !== generation || !running) return; // stopped or restarted meanwhile
    if (failures && !net.live) scheduleRefresh({ thread: true }); // catch up after a gap
    failures = 0;
    net.live = true;
    if (r.reset) scheduleRefresh({ thread: true });
    const first = last === null;
    last = r.last;
    if (!first) for (const e of r.events) handle(e);
    if (r.more || first) {
      timer = setTimeout(poll, 50);
      return;
    }
  } catch {
    if (gen !== generation) return;
    failures += 1;
    if (failures >= 2) net.live = false;
    timer = setTimeout(poll, Math.min(30000, 2000 * failures));
    return;
  }
  // Visible: the server already waited, so ask again straight away.
  timer = setTimeout(poll, document.visibilityState === 'visible' ? 150 : 30000);
}

function onVisible() {
  if (document.visibilityState === 'visible' && running) {
    clearTimeout(timer);
    generation += 1; // a background request may still be out; start a fresh held one
    poll();
  }
}

export function startLive() {
  stopLive();
  generation += 1;
  running = true;
  last = null;
  poll();
  document.addEventListener('visibilitychange', onVisible);
  infoTimer = setInterval(() => loadInfo().catch(() => {}), 30000);
}

export function stopLive() {
  running = false;
  generation += 1;
  clearTimeout(timer);
  clearInterval(infoTimer);
  document.removeEventListener('visibilitychange', onVisible);
}

// The tab title is set by the mail page (<svelte:head>); Kern keeps its own icon.
export function updateTitle() {}

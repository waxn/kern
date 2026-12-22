<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // The sidebar in Mail mode: Kern's head, a large Compose button, Home, then the mailboxes.
  // Search lives in the bar over the mail (components/Shell.svelte); Ctrl K still opens it.
  import './mail.css';
  import { onMount } from 'svelte';
  import { page } from '$app/state';
  import { House, PenSquare } from '@lucide/svelte';
  import { goto } from '$app/navigation';
  import SidebarHead from '#lib/components/SidebarHead.svelte';
  import { prefs } from '#lib/state/prefs.svelte.ts';
  import { surface } from '#lib/state/surface.ts';
  import { ui as kernUi } from '#lib/state/ui.svelte.ts';
  import { loadFolders, loadInfo, loadPackages, loadScheduled } from './state.svelte.js';
  import { openCompose } from './compose.svelte.js';
  import Sidebar from './components/Sidebar.svelte';

  const path = $derived(page.url.pathname);
  // Inside /mail the mail shell loads all of this itself.
  onMount(() => {
    if (!page.url.pathname.startsWith('/mail')) {
      loadFolders().catch(() => {});
      loadInfo().catch(() => {});
      loadPackages();
      loadScheduled();
    }
  });
  function home(e) {
    if (e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    kernUi.mobileNav = false;
    goto('/');
  }
  async function compose() {
    kernUi.mobileNav = false;
    if (!page.url.pathname.startsWith('/mail')) await goto(prefs.lastMailPath?.startsWith('/mail') ? prefs.lastMailPath : '/mail/inbox');
    openCompose();
  }
</script>

<aside class="mail-side" style:width="{prefs.sidebarWidth}px">
  <SidebarHead mode="mail" />
  <div class="top">
    <button class="compose" onclick={compose} title="Compose (c)"><PenSquare size={15} strokeWidth={1.75} /><span>Compose</span><kbd>C</kbd></button>
    <!-- On the mail address "/" is the inbox: Home would go nowhere (Kern's other parts are in the app switcher). -->
    {#if surface() !== 'mail'}<a class="nav" class:active={path === '/'} aria-current={path === '/' ? 'page' : undefined} href="/" onclick={home}><House size={15} strokeWidth={1.75} /><span>Home</span></a>{/if}
  </div>
  <div class="mail-app boxes"><Sidebar wide={true} embedded={true} /></div>
</aside>

<style>
  /* Same ground, rules and rows as the Notes sidebar (components/Sidebar.svelte). */
  .mail-side { position: relative; height: 100%; display: flex; flex-direction: column; background: var(--bg-side); border-right: 1px solid var(--border); user-select: none; font-size: 13.5px; }
  .top { padding: 2px 8px 4px; flex: none; }
  .nav { position: relative; display: flex; align-items: center; gap: 9px; width: 100%; height: var(--row-h); padding: 0 8px; border-radius: var(--r-sm); color: var(--text-2); text-decoration: none; }
  .nav:hover { background: var(--hover); color: var(--text); }
  .nav.active { background: var(--active); color: var(--text); }
  /* The level line: the page you are on, marked at the sidebar's edge. */
  .nav.active::before { content: ''; position: absolute; left: -8px; top: 5px; bottom: 5px; width: var(--level-w); background: var(--level); border-radius: 0 1px 1px 0; }
  .nav span { flex: 1; text-align: left; }
  /* Compose: Notes' "New page" row (ink, accent on the icon), a step stronger: a faint accent wash and a ruled edge. */
  .compose {
    position: relative; display: flex; align-items: center; gap: 9px; width: 100%; height: 32px; margin: 4px 0 6px; padding: 0 8px;
    border-radius: var(--r-sm); border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--border));
    background: color-mix(in srgb, var(--accent) 11%, transparent); color: var(--text); font-weight: 650; cursor: pointer;
    transition: background 0.12s var(--ease), border-color 0.12s var(--ease);
  }
  .compose :global(svg) { color: var(--accent); }
  .compose:hover { background: color-mix(in srgb, var(--accent) 18%, transparent); border-color: var(--accent); }
  .compose span { flex: 1; text-align: left; }
  .compose kbd { border: 0; background: none; padding: 0; }
  .boxes { flex: 1; min-height: 0; display: flex; flex-direction: column; height: auto; }
  /* Doubled class: beats the shell's phone rule for Kern's own .sidebar. */
  .boxes.boxes :global(.mail-sidebar) { flex: 1; min-height: 0; width: 100% !important; border-right: 0; }
</style>

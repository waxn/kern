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
    <button class="compose" onclick={compose} title="Compose (c)"><PenSquare size={17} strokeWidth={1.9} /><span>Compose</span></button>
    <!-- On the mail address "/" is the inbox: Home would go nowhere (Kern's other parts are in the app switcher). -->
    {#if surface() !== 'mail'}<a class="nav" class:active={path === '/'} href="/" onclick={home}><House size={15} strokeWidth={1.75} /><span>Home</span></a>{/if}
  </div>
  <div class="mail-app boxes"><Sidebar wide={true} embedded={true} /></div>
</aside>

<style>
  .mail-side { height: 100%; display: flex; flex-direction: column; background: var(--bg-side); user-select: none; font-size: 13.5px; }
  .top { padding: 2px 8px 6px; flex: none; }
  .nav { display: flex; align-items: center; gap: 10px; width: 100%; height: 32px; padding: 0 12px; border-radius: var(--r-sm); color: var(--text-2); text-decoration: none; }
  .nav:hover { background: var(--hover); color: var(--text); }
  .nav.active { background: var(--active); color: var(--text); }
  .nav span { flex: 1; text-align: left; }
  /* The one big button: Compose, a filled pill in the accent. */
  .compose {
    display: flex; align-items: center; justify-content: center; gap: 9px; width: 100%; height: 42px; margin: 4px 0 10px;
    border-radius: var(--r-full); background: var(--accent); color: var(--on-accent); font-weight: 600; font-size: 14px; cursor: pointer;
    box-shadow: 0 1px 2px rgb(0 0 0 / 0.12), inset 0 1px 0 rgb(255 255 255 / 0.18);
    transition: filter 0.12s var(--ease), box-shadow 0.12s var(--ease), transform 0.12s var(--ease);
  }
  .compose:hover { filter: brightness(1.06); box-shadow: 0 3px 10px color-mix(in srgb, var(--accent) 35%, transparent); }
  .compose:active { transform: translateY(1px); }
  .boxes { flex: 1; min-height: 0; display: flex; flex-direction: column; height: auto; }
  /* Doubled class: beats the shell's phone rule for Kern's own .sidebar. */
  .boxes.boxes :global(.mail-sidebar) { flex: 1; min-height: 0; width: 100% !important; border-right: 0; }
</style>

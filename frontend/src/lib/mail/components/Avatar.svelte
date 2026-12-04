<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // A person's picture, or their initials on a color of their own.
  import { onMount } from 'svelte';
  import { hue, initials } from '../format.js';
  import { loadPhotos, photoUrl } from '../photos.svelte.js';

  let { addr = '', name = '', size = 38, version = undefined } = $props();
  const url = $derived(photoUrl(addr, version));
  let failed = $state('');
  onMount(() => loadPhotos());
</script>

<span class="avatar display" aria-hidden="true" style:width={`${size}px`} style:height={`${size}px`}
      style:font-size={`${Math.round(size * 0.39)}px`} style:background={`var(--tint-${(hue(addr) % 6) + 1})`}>
  {#if url && failed !== url}
    <img src={url} alt="" loading="lazy" onerror={() => (failed = url)} />
  {:else}
    {initials({ name, addr })}
  {/if}
</span>

<style>
  .avatar {
    flex: none; display: grid; place-items: center; border-radius: 50%; overflow: hidden; color: var(--text);
    position: relative; pointer-events: none; box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--text) 8%, transparent);
  }
  img { width: 100%; height: 100%; object-fit: cover; }
</style>

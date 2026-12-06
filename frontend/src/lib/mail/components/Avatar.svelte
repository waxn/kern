<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // A person's picture, or their initials on a color of their own.
  import { onMount } from 'svelte';
  import { hue, initials } from '../format.js';
  import { loadPhotos, photos, photoUrl, wantPhoto } from '../photos.svelte.js';

  // brand: this message passed DMARC for its domain, so the company's logo may stand in.
  // want: ask the server to look for a picture now if there is none (an opened message).
  let { addr = '', name = '', size = 38, version = undefined, brand = false, want = false } = $props();
  const url = $derived(photoUrl(addr, version, brand));
  let failed = $state('');
  let loaded = $state('');
  onMount(() => loadPhotos());
  $effect(() => {
    if (want && photos.ready && !url && addr) wantPhoto(addr);
  });
</script>

<span class="avatar display" aria-hidden="true" style:width={`${size}px`} style:height={`${size}px`}
      style:font-size={`${Math.round(size * 0.39)}px`} style:background={`var(--tint-${(hue(addr) % 6) + 1})`}>
  {initials({ name, addr })}
  {#if url && failed !== url}
    <img src={url} alt="" loading="lazy" class:in={loaded === url} onload={() => (loaded = url)} onerror={() => (failed = url)} />
  {/if}
</span>

<style>
  .avatar {
    flex: none; display: grid; place-items: center; border-radius: 50%; overflow: hidden; color: var(--text);
    position: relative; pointer-events: none; box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--text) 8%, transparent);
  }
  img { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: 0; transition: opacity 0.18s ease; background: var(--bg-elev); }
  img.in { opacity: 1; }
</style>

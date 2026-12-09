<script lang="ts">
	// Built-in CMS for blog apps: write and edit Markdown posts. Each save is a commit in the app's git repo.
	import { FilePlus2, Save, Trash2, Eye, EyeOff } from '@lucide/svelte';
	import { onMount } from 'svelte';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { appsApi, type App, type BlogPost } from './types.ts';

	let { app }: { app: App } = $props();

	let posts = $state<BlogPost[]>([]);
	let editable = $state(true);
	let loaded = $state(false);
	let cur = $state<BlogPost | null>(null); // the draft being edited
	let orig = $state(''); // slug it was loaded under ('' = new)
	let saving = $state(false);
	let dirty = $state(false);
	let preview = $state(false);

	async function load() {
		try {
			const b = await appsApi.blog(app.slug);
			posts = b.posts;
			editable = b.editable !== false;
		} catch (e) { ui.error(e); }
		loaded = true;
	}
	onMount(load);

	const today = () => new Date().toISOString().slice(0, 10);
	function fresh() {
		cur = { slug: '', title: '', date: today(), summary: '', draft: true, body: '' };
		orig = ''; dirty = false; preview = false;
	}
	function pick(p: BlogPost) {
		if (dirty && !confirm('Discard unsaved changes?')) return;
		cur = { ...p }; orig = p.slug; dirty = false; preview = false;
	}
	async function save(publish?: boolean) {
		if (!cur || !cur.title.trim()) { ui.error(new Error('Give the post a title.')); return; }
		saving = true;
		try {
			if (publish !== undefined) cur.draft = !publish;
			const r = await appsApi.blogSave(app.slug, { ...cur, slug: orig, new_slug: cur.slug || undefined });
			orig = r.slug; cur.slug = r.slug; dirty = false;
			await load();
		} catch (e) { ui.error(e); } finally { saving = false; }
	}
	async function remove() {
		if (!cur || !orig || !confirm(`Delete “${cur.title}”? This commits the deletion to git.`)) return;
		try { await appsApi.blogDelete(app.slug, orig); cur = null; orig = ''; dirty = false; await load(); } catch (e) { ui.error(e); }
	}

	// Minimal Markdown preview (same subset the site renders).
	const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
	function md(src: string) {
		return src.split(/\n{2,}/).map((b) => {
			b = esc(b.trim());
			const h = b.match(/^(#{1,4})\s+(.*)/);
			const inl = (t: string) => t.replace(/`([^`]+)`/g, '<code>$1</code>').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>').replace(/\*([^*]+)\*/g, '<i>$1</i>');
			if (h) return `<h${h[1].length + 1}>${inl(h[2])}</h${h[1].length + 1}>`;
			if (/^([-*]|\d+\.)\s/m.test(b)) return '<ul>' + b.split('\n').map((l) => `<li>${inl(l.replace(/^([-*]|\d+\.)\s+/, ''))}</li>`).join('') + '</ul>';
			return `<p>${inl(b).replace(/\n/g, ' ')}</p>`;
		}).join('');
	}
</script>

<div class="cms">
	<aside>
		<button class="btn primary" onclick={fresh} disabled={!editable}><FilePlus2 size={14} /> New post</button>
		{#if !loaded}<p class="faint small">Loading…</p>
		{:else if !posts.length}<p class="faint small">No posts yet.</p>{/if}
		{#each posts as p (p.slug)}
			<button class="item" class:on={orig === p.slug} onclick={() => pick(p)}>
				<b>{p.title}</b>
				<span class="faint small">{p.date}{#if p.draft} · <em>draft</em>{/if}</span>
			</button>
		{/each}
	</aside>

	<section>
		{#if !cur}
			<div class="empty faint">Pick a post to edit, or start a new one. Every save is committed to this app's git repository{app.repo ? ` (${app.repo})` : ''} and the site redeploys.</div>
		{:else}
			<input class="input title" placeholder="Post title" bind:value={cur.title} oninput={() => (dirty = true)} />
			<div class="meta">
				<label class="field"><span>Date</span><input class="input" type="date" bind:value={cur.date} oninput={() => (dirty = true)} /></label>
				<label class="field"><span>Address <em>/#/…</em></span><input class="input mono" placeholder={orig || 'auto from title'} bind:value={cur.slug} oninput={() => (dirty = true)} /></label>
			</div>
			<label class="field"><span>Summary</span><input class="input" maxlength="300" bind:value={cur.summary} oninput={() => (dirty = true)} /></label>
			<div class="bar">
				<button class="btn" class:on={!preview} onclick={() => (preview = false)}>Write</button>
				<button class="btn" class:on={preview} onclick={() => (preview = true)}>Preview</button>
				<span class="faint small">{cur.draft ? 'Draft: hidden from the site' : 'Published'}</span>
			</div>
			{#if preview}
				<div class="prev">{@html md(cur.body)}</div>
			{:else}
				<textarea class="input body mono" rows="18" placeholder="Write in Markdown…" bind:value={cur.body} oninput={() => (dirty = true)}></textarea>
			{/if}
			<div class="actions">
				<button class="btn primary" disabled={saving || !editable} onclick={() => save()}><Save size={14} /> {saving ? 'Saving…' : 'Save'}</button>
				{#if cur.draft}<button class="btn" disabled={saving || !editable} onclick={() => save(true)}><Eye size={14} /> Publish</button>
				{:else}<button class="btn" disabled={saving || !editable} onclick={() => save(false)}><EyeOff size={14} /> Unpublish</button>{/if}
				{#if orig}<button class="btn danger" onclick={remove}><Trash2 size={14} /> Delete</button>{/if}
			</div>
		{/if}
	</section>
</div>

<style>
	.cms { display: grid; grid-template-columns: 240px 1fr; gap: 18px; align-items: start; }
	aside { display: flex; flex-direction: column; gap: 6px; }
	.item { text-align: left; display: flex; flex-direction: column; padding: 8px 10px; border: 1px solid var(--border); border-radius: 8px; }
	.item.on { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 7%, transparent); }
	section { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
	.title { font-size: 20px; font-weight: 600; }
	.meta { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
	.bar { display: flex; gap: 6px; align-items: center; }
	.bar .on { border-color: var(--accent); }
	.body { min-height: 320px; resize: vertical; }
	.prev { border: 1px solid var(--border); border-radius: 8px; padding: 14px 18px; min-height: 200px; }
	.actions { display: flex; gap: 8px; flex-wrap: wrap; }
	.empty { padding: 40px 10px; }
	@media (max-width: 700px) { .cms { grid-template-columns: 1fr; } .meta { grid-template-columns: 1fr; } }
</style>

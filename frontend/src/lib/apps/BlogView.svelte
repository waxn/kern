<script lang="ts">
	// Built-in CMS for blog apps: write and edit Markdown posts. Each save is a commit in the app's git repo.
	import { ArrowLeft, Eye, EyeOff, FilePlus2, Save, Trash2 } from '@lucide/svelte';
	import { onMount } from 'svelte';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { mod, modKey } from '#lib/util.ts';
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
	let listOpen = $state(true); // narrow screens: show the post list instead of the editor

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
		if (dirty && !confirm('Discard unsaved changes?')) return;
		cur = { slug: '', title: '', date: today(), summary: '', draft: true, body: '' };
		orig = ''; dirty = false; preview = false; listOpen = false;
	}
	function pick(p: BlogPost) {
		if (dirty && !confirm('Discard unsaved changes?')) return;
		cur = { ...p }; orig = p.slug; dirty = false; preview = false; listOpen = false;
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
		try { await appsApi.blogDelete(app.slug, orig); cur = null; orig = ''; dirty = false; listOpen = true; await load(); } catch (e) { ui.error(e); }
	}

	// Ctrl/Cmd+S saves the open post.
	function onKey(e: KeyboardEvent) {
		if (!mod(e) || e.altKey || e.shiftKey || e.key.toLowerCase() !== 's' || !cur) return;
		e.preventDefault();
		if (editable && !saving) save();
	}

	const words = $derived(cur && cur.body.trim() ? cur.body.trim().split(/\s+/).length : 0);

	// Markdown preview. The source is escaped before any markup is added, so the only HTML that
	// reaches {@html} is the tags built below.
	const esc = (s: string) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
	/** Links may be http(s), mailto, or relative. Anything else (javascript:, data:, …) becomes "#". Whitespace is ignored for the check, as browsers do. */
	function safeUrl(raw: string): string {
		const u = raw.trim();
		const probe = u.replace(/[\u0000- \u007f]/g, '');
		return /^[a-z][a-z0-9+.-]*:/i.test(probe) && !/^(https?|mailto):/i.test(probe) ? '#' : u;
	}
	/** Inline spans on one line of already-escaped text. Code, images and links are set aside first so their contents stay literal. */
	function inline(text: string): string {
		const kept: string[] = [];
		const stash = (html: string) => `\u0000${kept.push(html) - 1}\u0000`;
		let t = text
			.replace(/`([^`]+)`/g, (_, c) => stash(`<code>${c}</code>`))
			.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, alt, src) => stash(`<img src="${safeUrl(src)}" alt="${alt}" loading="lazy">`))
			.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, href) => stash(`<a href="${safeUrl(href)}" target="_blank" rel="noopener noreferrer">${label}</a>`));
		t = t.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
			.replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<em>$2</em>')
			.replace(/~~([^~]+)~~/g, '<s>$1</s>');
		return t.replace(/\u0000(\d+)\u0000/g, (_, i) => kept[+i]);
	}
	/** Does this line begin a block (so it ends a paragraph)? */
	const startsBlock = (l: string) => /^\s*(```|#{1,6}\s|&gt;|[-*+]\s|\d+[.)]\s)/.test(l) || /^\s*([-*_])(\s*\1){2,}\s*$/.test(l);
	/** Block rendering. Takes escaped text; blockquotes recurse on the already-escaped lines. */
	function blocks(src: string): string {
		const lines = src.split('\n');
		const out: string[] = [];
		const bullet = /^\s*[-*+]\s+(.*)$/;
		const ordered = /^\s*\d+[.)]\s+(.*)$/;
		let i = 0;
		while (i < lines.length) {
			const line = lines[i];
			if (!line.trim()) { i++; continue; }

			// Fenced code: everything up to the closing fence is literal.
			const fence = line.match(/^\s*```\s*([\w+#.-]*)\s*$/);
			if (fence) {
				const code: string[] = [];
				i++;
				while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) code.push(lines[i++]);
				i++; // the closing fence, or the end of the text
				out.push(`<pre><code${fence[1] ? ` class="language-${fence[1]}"` : ''}>${code.join('\n')}</code></pre>`);
				continue;
			}

			const h = line.match(/^\s*(#{1,6})\s+(.+?)\s*$/);
			if (h) {
				const n = Math.min(h[1].length + 1, 6);
				out.push(`<h${n}>${inline(h[2])}</h${n}>`);
				i++;
				continue;
			}

			if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.push('<hr>'); i++; continue; }

			if (/^\s*&gt;/.test(line)) {
				const quoted: string[] = [];
				while (i < lines.length && /^\s*&gt;/.test(lines[i])) quoted.push(lines[i++].replace(/^\s*&gt; ?/, ''));
				out.push(`<blockquote>${blocks(quoted.join('\n'))}</blockquote>`);
				continue;
			}

			if (bullet.test(line) || ordered.test(line)) {
				const tag = ordered.test(line) ? 'ol' : 'ul';
				const items: string[] = [];
				while (i < lines.length && lines[i].trim()) {
					const m = (tag === 'ol' ? ordered : bullet).exec(lines[i]);
					if (m) items.push(m[1]);
					else if (bullet.test(lines[i]) || ordered.test(lines[i])) break; // the other kind starts a new list
					else if (items.length) items[items.length - 1] += ' ' + lines[i].trim(); // wrapped line
					else break;
					i++;
				}
				out.push(`<${tag}>${items.map((t) => `<li>${inline(t)}</li>`).join('')}</${tag}>`);
				continue;
			}

			// Paragraph: consecutive lines, joined with spaces. The first line is always taken so the loop advances.
			const para = [lines[i++].trim()];
			while (i < lines.length && lines[i].trim() && !startsBlock(lines[i])) para.push(lines[i++].trim());
			out.push(`<p>${inline(para.join(' '))}</p>`);
		}
		return out.join('');
	}
	function md(src: string): string {
		return blocks(esc(src.replace(/\u0000/g, '').replace(/\r\n?/g, '\n')));
	}
</script>

<svelte:window onkeydown={onKey} />

<div class="cms" class:list-mode={listOpen || !cur}>
	<aside>
		<button class="btn primary" onclick={fresh} disabled={!editable}><FilePlus2 size={14} /> New post</button>
		{#if !loaded}<p class="faint small">Loading…</p>
		{:else if !posts.length}<p class="faint small">No posts yet.</p>{/if}

		<div class="items">
			{#each posts as p (p.slug)}
				<button class="item" class:on={orig === p.slug} onclick={() => pick(p)}>
					<span class="head"><b class="truncate">{p.title || 'Untitled'}</b><span class="chip" data-c={p.draft ? 'gray' : 'green'}>{p.draft ? 'Draft' : 'Published'}</span></span>
					<span class="faint small">{p.date}</span>
				</button>
			{/each}
		</div>

		<!-- Narrow screens: the list collapses to a select. -->
		{#if posts.length}
			<select class="input pick" aria-label="Choose a post" value={orig} onchange={(e) => { const p = posts.find((x) => x.slug === e.currentTarget.value); if (p) pick(p); e.currentTarget.value = orig; }}>
				<option value="" disabled>Choose a post…</option>
				{#each posts as p (p.slug)}<option value={p.slug}>{p.title || 'Untitled'}{p.draft ? ' (draft)' : ''}</option>{/each}
			</select>
		{/if}
		{#if cur}<button class="btn ghost pick-back" onclick={() => (listOpen = false)}>Continue editing “{cur.title || 'Untitled'}”</button>{/if}
	</aside>

	<section>
		{#if !cur}
			<div class="empty faint">Pick a post to edit, or start a new one. Every save is committed to this app's git repository{app.repo ? ` (${app.repo})` : ''} and the site redeploys.</div>
		{:else}
			<header class="top">
				<button class="btn ghost back" onclick={() => (listOpen = true)}><ArrowLeft size={14} /> Posts</button>
				<div class="seg" role="group" aria-label="View">
					<button class:on={!preview} aria-pressed={!preview} onclick={() => (preview = false)}>Write</button>
					<button class:on={preview} aria-pressed={preview} onclick={() => (preview = true)}>Preview</button>
				</div>
				<span class="grow"></span>
				<span class="faint small">{words} {words === 1 ? 'word' : 'words'}</span>
			</header>

			<input class="title" placeholder="Post title" aria-label="Post title" bind:value={cur.title} oninput={() => (dirty = true)} />

			<details class="details">
				<summary>Details</summary>
				<div class="meta">
					<label class="field"><span>Date</span><input class="input" type="date" bind:value={cur.date} oninput={() => (dirty = true)} /></label>
					<label class="field"><span>Address <em>/#/…</em></span><input class="input mono" placeholder={orig || 'auto from title'} bind:value={cur.slug} oninput={() => (dirty = true)} /></label>
					<label class="field wide"><span>Summary</span><input class="input" maxlength="300" bind:value={cur.summary} oninput={() => (dirty = true)} /></label>
				</div>
			</details>

			{#if preview}
				<article class="prev rt">{@html md(cur.body)}</article>
			{:else}
				<textarea class="input body mono" placeholder="Write in Markdown…" aria-label="Post body" bind:value={cur.body} oninput={() => (dirty = true)}></textarea>
			{/if}

			<footer class="actionbar">
				<span class="savestate" class:dirty><i></i>{dirty ? 'Unsaved changes' : cur.draft ? 'Draft · hidden from the site' : 'Published'}</span>
				{#if orig}<button class="btn danger" onclick={remove}><Trash2 size={14} /> Delete</button>{/if}
				<span class="grow"></span>
				{#if cur.draft}<button class="btn" disabled={saving || !editable} onclick={() => save(true)}><Eye size={14} /> Publish</button>
				{:else}<button class="btn" disabled={saving || !editable} onclick={() => save(false)}><EyeOff size={14} /> Unpublish</button>{/if}
				<button class="btn primary" disabled={saving || !editable} title="Save ({modKey} S)" onclick={() => save()}><Save size={14} /> {saving ? 'Saving…' : 'Save'}</button>
			</footer>
		{/if}
	</section>
</div>

<style>
	.cms { display: grid; grid-template-columns: 240px minmax(0, 1fr); gap: 22px; align-items: start; }
	aside {
		position: sticky; top: 0; display: flex; flex-direction: column; gap: 6px;
		max-height: calc(100dvh - 24px); overflow-y: auto; padding-bottom: 12px; background: var(--bg);
	}
	.items { display: flex; flex-direction: column; gap: 6px; }
	.item {
		display: flex; flex-direction: column; gap: 2px; min-width: 0; text-align: left;
		padding: 8px 10px; border: 1px solid var(--border); border-radius: var(--r-sm);
		transition: background 0.12s var(--ease), border-color 0.12s var(--ease);
	}
	.item:hover { background: var(--hover); }
	.item.on { border-color: var(--accent); background: color-mix(in srgb, var(--accent) 7%, transparent); }
	.head { display: flex; align-items: center; gap: 6px; min-width: 0; }
	.head b { flex: 1; min-width: 0; font-weight: 550; }
	.head .chip { flex: none; height: 18px; padding: 0 6px; font-size: 11px; }
	.pick, .pick-back, .back { display: none; }
	.small { font-size: 12.5px; }
	.mono { font-family: var(--font-mono); }
	.grow { flex: 1; }

	section { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
	.top { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
	.seg { display: flex; padding: 2px; border-radius: var(--r-full); background: var(--surface-2); }
	.seg button { padding: 3px 12px; border-radius: var(--r-full); color: var(--text-2); }
	.seg button.on { background: var(--bg); color: var(--text); box-shadow: 0 0 0 1px var(--border-strong); }

	.title {
		width: 100%; height: auto; padding: 4px 0; border: 0; border-radius: 0; background: none; outline: none;
		font-size: 28px; font-weight: 650; letter-spacing: -0.015em; line-height: 1.2;
	}
	.title::placeholder { color: var(--text-3); }

	.details { border-bottom: 1px solid var(--border); padding-bottom: 10px; }
	.details summary { cursor: pointer; list-style: none; color: var(--text-3); font-size: 12.5px; user-select: none; }
	.details summary::-webkit-details-marker { display: none; }
	.details summary::before { content: '▸ '; }
	.details[open] summary::before { content: '▾ '; }
	.details summary:hover { color: var(--text-2); }
	.meta { display: grid; grid-template-columns: 150px minmax(0, 1fr) minmax(0, 2fr); gap: 10px; margin-top: 10px; }
	.field { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
	.field span { font-size: 12px; color: var(--text-3); }
	.field em { font-style: normal; }

	.body {
		width: 100%; min-height: 360px; height: auto; padding: 12px 14px; resize: vertical;
		font-size: 14.5px; line-height: 1.65;
	}
	.prev {
		min-height: 360px; padding: 18px 26px; border: 1px solid var(--border); border-radius: var(--r-sm);
		background: var(--surface); font-size: 15.5px; line-height: 1.7;
	}
	.prev :global(h2), .prev :global(h3), .prev :global(h4), .prev :global(h5), .prev :global(h6) {
		margin: 1.3em 0 0.45em; line-height: 1.25; font-weight: 650; letter-spacing: -0.01em;
	}
	.prev :global(h2) { font-size: 1.55em; }
	.prev :global(h3) { font-size: 1.3em; }
	.prev :global(h4) { font-size: 1.12em; }
	.prev :global(h5), .prev :global(h6) { font-size: 1em; color: var(--text-2); }
	.prev > :global(:first-child) { margin-top: 0; }
	.prev :global(p), .prev :global(ul), .prev :global(ol), .prev :global(blockquote), .prev :global(pre), .prev :global(hr) { margin: 0 0 1em; }
	.prev :global(ul), .prev :global(ol) { padding-left: 1.5em; }
	.prev :global(li + li) { margin-top: 0.25em; }
	.prev :global(blockquote) { padding: 0.1em 0 0.1em 1em; border-left: 3px solid var(--accent); color: var(--text-2); }
	.prev :global(pre) {
		padding: 12px 14px; overflow-x: auto; border: 1px solid var(--border); border-radius: var(--r-sm);
		background: var(--surface-2); font: 13px/1.55 var(--font-mono);
	}
	.prev :global(pre code) { padding: 0; border-radius: 0; background: none; color: var(--text); font: inherit; }
	.prev :global(hr) { border: 0; border-top: 1px solid var(--border-strong); }
	.prev :global(img) { display: block; max-width: 100%; height: auto; border-radius: var(--r-sm); }
	.prev :global(s) { color: var(--text-2); }

	.actionbar {
		position: sticky; bottom: 0; z-index: 2; display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
		padding: 10px 0 12px; background: var(--bg); border-top: 1px solid var(--border);
	}
	.savestate { display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; color: var(--text-3); }
	.savestate i { width: 7px; height: 7px; border-radius: 50%; background: var(--border-strong); }
	.savestate.dirty { color: var(--text-2); }
	.savestate.dirty i { background: var(--accent); }

	.empty { padding: 40px 10px; }

	@media (max-width: 700px) {
		.cms { grid-template-columns: 1fr; gap: 14px; }
		aside { position: static; max-height: none; overflow: visible; padding-bottom: 0; background: none; }
		.items { display: none; }
		.pick { display: block; width: 100%; }
		.pick-back { display: inline-flex; justify-content: flex-start; width: 100%; overflow: hidden; text-overflow: ellipsis; }
		.back { display: inline-flex; }
		.cms.list-mode section { display: none; }
		.cms:not(.list-mode) aside { display: none; }
		.meta { grid-template-columns: 1fr; }
		.title { font-size: 22px; }
		.body { min-height: 260px; }
		.prev { min-height: 260px; padding: 14px 16px; }
		.actionbar .btn { flex: 1 1 auto; justify-content: center; }
		.actionbar .grow { display: none; }
	}
</style>

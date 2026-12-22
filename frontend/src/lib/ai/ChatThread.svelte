<script lang="ts">
	import { Bookmark, Globe, Mail, ShieldCheck, X } from '@lucide/svelte';
	import { open } from '../state/tabs.ts';
	import { ws } from '../state/workspace.svelte.ts';
	import { SCOPE_LABELS, type ChatMessage, type ChatPending, type ChatScope, type PermissionAnswer } from './chat.ts';
	import { renderMarkdown } from './md.ts';
	import Sparkle from './Sparkle.svelte';

	let { messages, sending = false, pendingText = '', live = '', compact = false, pending = null, granted = [], answering = null, onanswer, onrevoke }: {
		messages: ChatMessage[]; sending?: boolean; pendingText?: string; compact?: boolean;
		/** The answer as it is being written (streamed), shown in place of "Working on it…". */
		live?: string;
		/** A permission request the assistant is waiting on. */
		pending?: ChatPending | null; granted?: ChatScope[]; answering?: PermissionAnswer | null;
		onanswer?: (a: PermissionAnswer) => void; onrevoke?: (s: ChatScope) => void;
	} = $props();

	let mailAsk = $derived(!!pending?.scopes.includes('mail.read'));
	let askTitle = $derived(
		!pending ? '' : pending.scopes.length > 1 ? 'Intelligence is asking for permission'
		: mailAsk ? 'Intelligence wants to read your email' : 'Intelligence wants to change your bookmarks'
	);

	const linkFor = (title: string) => {
		const t = title.trim().toLowerCase();
		const d = Object.values(ws.docs).find((x) => x.title.trim().toLowerCase() === t);
		return d ? `/doc/${d.id}` : null;
	};

	function clickProse(e: MouseEvent) {
		const a = (e.target as HTMLElement).closest('a.ref') as HTMLAnchorElement | null;
		if (a) {
			e.preventDefault();
			open(a.getAttribute('href')!, e);
		}
	}

	function stamp(iso: string) {
		const d = new Date(iso);
		const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
		return d.toDateString() === new Date().toDateString() ? time : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${time}`;
	}
	const price = (c: number) => (c === 0 ? '$0' : c < 0.01 ? '$' + Number(c.toPrecision(2)) : '$' + c.toFixed(c < 1 ? 3 : 2));
	/** Under an answer: when it came, how long it took, how fast the model wrote, and what it cost. */
	function meta(m: ChatMessage) {
		const out: { text: string; title: string }[] = [];
		if (m.at) out.push({ text: stamp(m.at), title: new Date(m.at).toLocaleString() });
		if (m.seconds != null) out.push({ text: `${m.seconds < 10 ? m.seconds.toFixed(1) : Math.round(m.seconds)} s`, title: 'Time to answer, tools and searches included' });
		if (m.tps) out.push({ text: `${m.tps >= 100 ? Math.round(m.tps) : m.tps} tok/s`, title: `${m.tokens} tokens written` });
		if (m.cost != null) out.push({ text: (m.costEstimated ? '≈ ' : '') + price(m.cost), title: m.costEstimated ? "Worked out from the provider's list prices" : 'What the provider charged for this answer' });
		else if (m.local) out.push({ text: 'Free', title: 'Answered on a machine you run' });
		return out;
	}

	const host = (url: string) => {
		try {
			return new URL(url).hostname.replace(/^www\./, '');
		} catch {
			return url;
		}
	};
</script>

<div class="thread" class:compact>
	{#each messages as m, i (i)}
		{#if m.role === 'user'}
			<div class="msg user"><div class="bubble">{m.text}</div></div>
		{:else}
			<div class="msg bot">
				<span class="avatar"><Sparkle size={compact ? 14 : 16} /></span>
				<div class="body">
					{#if m.actions?.length}
						<div class="actions">
							{#each m.actions as a, j (j)}
								{#if a.page}
									<a class="act" href="/doc/{a.page.id}" onclick={(e) => { e.preventDefault(); open(`/doc/${a.page!.id}`, e); }}>
										<b>{a.verb}</b>
										<span class="truncate">{a.page.icon ? a.page.icon + ' ' : ''}{a.page.title}</span>
										{#if a.detail}<span class="faint truncate">· {a.detail}</span>{/if}
									</a>
								{:else}
									<span class="act"><b>{a.verb}</b><span class="truncate">{a.detail}</span></span>
								{/if}
							{/each}
						</div>
					{/if}
					<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
					<div class="prose rt" onclick={clickProse}>{@html renderMarkdown(m.text, linkFor)}</div>
					{#if m.sources?.length}
						<div class="sources">
							<Globe size={12} class="faint" />
							{#each m.sources as s (s.url)}
								<a class="src" href={s.url} target="_blank" rel="noopener noreferrer" title={s.title}>{host(s.url)}</a>
							{/each}
						</div>
					{/if}
					{#if m.model || m.seconds != null}
						<div class="meta">
							{#if m.model}<span class="model" title="The model that answered">{m.model}</span>{/if}
							{#each meta(m) as x, k (k)}{#if k || m.model}<span class="dot" aria-hidden="true">·</span>{/if}<span title={x.title}>{x.text}</span>{/each}
						</div>
					{/if}
				</div>
			</div>
		{/if}
	{/each}
	{#if pending && !sending}
		<div class="msg bot">
			<span class="avatar"><Sparkle size={compact ? 14 : 16} /></span>
			<div class="body">
				<div class="ask" role="group" aria-label="Permission request">
					<div class="ask-head"><ShieldCheck size={15} />{askTitle}</div>
					<ul>
						{#each pending.asks as a, i (i)}
							<li>{#if a.scope === 'mail.read'}<Mail size={13} />{:else}<Bookmark size={13} />{/if}<span>{a.detail}</span></li>
						{/each}
					</ul>
					{#if mailAsk}<p class="ask-note">Read only: it cannot send, change or delete email, and web search is turned off for the rest of this chat.</p>{/if}
					{#if answering && live}
						<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
						<div class="prose rt live" onclick={clickProse}>{@html renderMarkdown(live, linkFor)}</div>
					{:else if answering}
						<span class="thinking">{answering === 'deny' ? 'Telling it no…' : 'Working on it…'}</span>
					{:else}
						<div class="ask-btns">
							<button class="btn primary" onclick={() => onanswer?.('once')}>Allow once</button>
							<button class="btn" onclick={() => onanswer?.('chat')} title="Don't ask again in this conversation">Allow in this chat</button>
							<button class="btn ghost" onclick={() => onanswer?.('deny')}>Don't allow</button>
						</div>
					{/if}
				</div>
			</div>
		</div>
	{/if}
	{#if granted.length && onrevoke}
		<div class="grants">
			<ShieldCheck size={12} />Allowed in this chat:
			{#each granted as g (g)}
				<button class="grant" title="Ask me again next time" onclick={() => onrevoke?.(g)}>{SCOPE_LABELS[g] ?? g}<X size={11} /></button>
			{/each}
		</div>
	{/if}
	{#if sending}
		<div class="msg user"><div class="bubble">{pendingText}</div></div>
		<div class="msg bot">
			<span class="avatar busy"><Sparkle size={compact ? 14 : 16} /></span>
			<div class="body">
				{#if live}
					<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
					<div class="prose rt live" onclick={clickProse}>{@html renderMarkdown(live, linkFor)}</div>
				{:else}
					<span class="thinking">Working on it…</span>
				{/if}
			</div>
		</div>
	{/if}
</div>

<style>
	.thread { display: flex; flex-direction: column; gap: 18px; }
	.thread.compact { gap: 14px; font-size: 13.5px; }
	.msg.user { display: flex; justify-content: flex-end; }
	.bubble { max-width: 85%; padding: 8px 13px; border-radius: var(--r-lg) var(--r-lg) var(--r-xs) var(--r-lg); background: var(--surface-2); white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.5; }
	.compact .bubble { padding: 6px 11px; }
	.msg.bot { display: flex; gap: 12px; align-items: flex-start; }
	.compact .msg.bot { gap: 9px; }
	.avatar { flex: none; display: grid; place-items: center; width: 28px; height: 28px; border-radius: var(--r-sm); border: 1px solid var(--border-strong); background: var(--surface); }
	.compact .avatar { width: 24px; height: 24px; border-radius: var(--r-sm); }
	.avatar.busy :global(.sparkle) { animation: star-breathe 1.6s ease-in-out infinite; transform-origin: center; }
	@keyframes star-breathe { 0%, 100% { transform: scale(0.78); opacity: 0.65; } 50% { transform: scale(1.08); opacity: 1; } }
	@media (prefers-reduced-motion: reduce) { .avatar.busy :global(.sparkle) { animation: none; } }
	.body { flex: 1; min-width: 0; padding-top: 3px; }
	.thinking { background: linear-gradient(90deg, var(--text-3), var(--text), var(--text-3)); background-size: 200% 100%; -webkit-background-clip: text; background-clip: text; color: transparent; animation: shimmer 1.8s linear infinite; }
	@keyframes shimmer { from { background-position: 200% 0; } to { background-position: -200% 0; } }
	.actions { display: flex; flex-direction: column; gap: 4px; margin-bottom: 8px; }
	.act { display: flex; align-items: center; gap: 6px; max-width: 100%; width: fit-content; padding: 4px 10px; border-radius: var(--r-sm); font-size: 12.5px; text-decoration: none; color: var(--text-2);
		border: 1px solid color-mix(in srgb, var(--accent) 25%, var(--border)); background: color-mix(in srgb, var(--accent) 6%, transparent); }
	a.act:hover { color: var(--text); border-color: color-mix(in srgb, var(--accent) 50%, var(--border)); }
	.act b { font-weight: 600; color: var(--accent); white-space: nowrap; }
	.prose { line-height: 1.6; }
	.prose :global(p) { margin: 0 0 8px; }
	.prose :global(p:last-child) { margin-bottom: 0; }
	.prose :global(ul), .prose :global(ol) { margin: 0 0 8px; padding-left: 22px; }
	.prose :global(h4) { margin: 10px 0 4px; font-size: 14.5px; }
	.prose :global(pre) { margin: 0 0 8px; padding: 10px 12px; border-radius: var(--r-sm); background: var(--code-bg); overflow-x: auto; font: 12.5px/1.5 var(--font-mono); }
	.prose :global(pre code) { background: none; padding: 0; color: inherit; }
	.prose :global(.table-wrap) { margin: 4px 0 10px; overflow-x: auto; border: 1px solid var(--border); border-radius: var(--r-sm); }
	.prose :global(table) { width: 100%; border-collapse: collapse; font-size: 13px; line-height: 1.45; }
	.prose :global(th), .prose :global(td) { padding: 7px 10px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--border); }
	.prose :global(th) { font-weight: 600; color: var(--text); background: var(--surface-2, var(--hover)); white-space: nowrap; }
	.prose :global(tr:last-child td) { border-bottom: 0; }
	.prose :global(td + td), .prose :global(th + th) { border-left: 1px solid var(--border); }
	.ask { padding: 10px 12px; border-radius: var(--r-md); border: 1px solid color-mix(in srgb, var(--accent) 40%, var(--border)); background: color-mix(in srgb, var(--accent) 6%, var(--surface)); }
	.ask-head { display: flex; align-items: center; gap: 7px; font-weight: 600; }
	.ask-head :global(svg) { color: var(--accent); flex: none; }
	.ask ul { margin: 8px 0 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 4px; }
	.ask li { display: flex; align-items: flex-start; gap: 7px; color: var(--text-2); font-size: 13px; line-height: 1.45; overflow-wrap: anywhere; }
	.ask li :global(svg) { flex: none; margin-top: 3px; }
	.ask-note { margin: 8px 0 0; font-size: 12px; color: var(--text-3); line-height: 1.45; }
	.ask-btns { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
	.ask-btns .btn { height: 28px; padding: 0 11px; font-size: 12.5px; }
	.ask .thinking { display: inline-block; margin-top: 10px; }
	.grants { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; margin-top: -6px; font-size: 11.5px; color: var(--text-3); }
	.grant { display: inline-flex; align-items: center; gap: 3px; padding: 1px 6px 1px 8px; border-radius: var(--r-md); background: var(--hover); color: var(--text-2); font-size: 11.5px; }
	.grant:hover { background: var(--active); color: var(--text); }
	.meta { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 6px; margin-top: 8px; font-size: 11.5px; color: var(--text-3); font-variant-numeric: tabular-nums; }
	.meta .model { font-family: var(--font-mono); font-size: 11px; }
	.dot { opacity: 0.6; }
	.live { margin-top: 10px; }
	.body > .live { margin-top: 0; }
	.sources { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; margin-top: 8px; }
	.src { padding: 1px 7px; border-radius: var(--r-md); font-size: 11.5px; color: var(--text-2); text-decoration: none; background: var(--hover); }
	.src:hover { color: var(--text); background: var(--active); }
</style>

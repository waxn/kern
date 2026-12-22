<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { ArrowUp, MessageSquarePlus, PanelLeft, Settings, Trash2 } from '@lucide/svelte';
	import { onMount, tick } from 'svelte';
	import { api, ApiError } from '#lib/api.ts';
	import { ai, choiceFor, type AiModel } from '#lib/ai/ai.svelte.ts';
	import { answerPermission, revokeGrant, sendChat, setChatModel, type Chat, type ChatModel, type ChatScope, type ChatSummary, type PermissionAnswer } from '#lib/ai/chat.ts';
	import ChatThread from '#lib/ai/ChatThread.svelte';
	import ModelPicker from '#lib/ai/ModelPicker.svelte';
	import Sparkle from '#lib/ai/Sparkle.svelte';
	import { ui } from '#lib/state/ui.svelte.ts';

	let chats = $state<ChatSummary[]>([]);
	let chat = $state<Chat | null>(null);
	let draft = $state('');
	let sending = $state(false);
	let pendingText = $state('');
	let answering = $state<PermissionAnswer | null>(null);
	let listOpen = $state(true);
	let input = $state<HTMLTextAreaElement>();
	let scroller = $state<HTMLDivElement>();

	const suggestions = [
		'What do I have due this week?',
		'Move “Essay” to Done on my Homework board',
		'Make a group for Chemistry with a calendar and a notes page',
		'Turn my most recent page into flashcards'
	];

	let current = $derived(page.url.searchParams.get('c'));
	let configured = $derived((ai.config?.configured || ai.config?.chat_ready) ?? true);

	async function loadList() {
		try {
			chats = await api.get<ChatSummary[]>('/chats');
		} catch (e) {
			ui.error(e);
		}
	}

	async function openChat(id: string | null) {
		if (!id) {
			chat = null;
			return;
		}
		if (chat?.id === id) return;
		try {
			chat = await api.get<Chat>(`/chats/${id}`);
			await scrollDown();
		} catch {
			chat = null;
			goto('/intelligence', { replaceState: true });
		}
	}

	$effect(() => {
		openChat(current);
	});

	onMount(() => {
		ai.load();
		loadList();
		input?.focus();
	});

	async function scrollDown() {
		await tick();
		scroller?.scrollTo({ top: scroller.scrollHeight, behavior: 'smooth' });
	}

	// The model for the next message. A chat keeps its own choice; before the first message the choice is held here.
	let pickedModel = $state<ChatModel | null>(null);
	// A new chat starts on the private model chosen for Intelligence, if any, else the default.
	const startModel = $derived(ai.config?.models?.find((m) => m.newChats) ?? ai.config?.models?.find((m) => m.default) ?? null);
	const effectiveModel = $derived.by(() => {
		if (chat) return chat.resolved ?? null;
		if (pickedModel) return { provider: pickedModel.provider ?? '', model: pickedModel.model ?? '', base_url: pickedModel.base_url ?? '', private_id: pickedModel.private_id };
		return startModel;
	});

	async function pickModel(m: AiModel) {
		if (!chat) {
			pickedModel = m.id === startModel?.id ? null : choiceFor(m);
			return;
		}
		const choice: ChatModel | null = m.default ? null : choiceFor(m);
		const target = chat;
		try {
			const updated = await setChatModel(target, choice);
			if (chat?.id === updated.id) chat = updated;
		} catch (e) {
			ui.error(e);
		}
	}

	function newChat() {
		goto('/intelligence');
		chat = null;
		pickedModel = null;
		draft = '';
		tick().then(() => input?.focus());
	}

	// The answer being written. A new round (after the assistant used a tool) starts its text afresh.
	let live = $state('');
	const atBottom = () => !scroller || scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
	async function onLive(text: string) {
		const follow = atBottom(); // follow the answer only if the reader hasn't scrolled up
		live = text;
		if (!follow) return;
		await tick();
		scroller?.scrollTo({ top: scroller.scrollHeight });
	}

	async function send(text = draft) {
		text = text.trim();
		if (!text || sending || answering) return;
		if (!(await ai.chatReady())) return;
		sending = true;
		pendingText = text;
		draft = '';
		await scrollDown();
		try {
			chat = await sendChat(chat, text, null, (c) => {
				chat = c;
				goto(`/intelligence?c=${c.id}`, { replaceState: true });
			}, null, chat ? null : pickedModel, onLive);
			loadList();
		} catch (e) {
			draft = text;
			if (e instanceof ApiError && e.data?.setup) goto('/settings?s=ai');
			ui.error(e);
		} finally {
			sending = false;
			pendingText = '';
			live = '';
			await scrollDown();
			input?.focus();
		}
	}

	async function remove(c: ChatSummary, e: MouseEvent) {
		e.stopPropagation();
		const ok = await ui.confirm({
			title: `Delete “${c.title}”?`, message: 'The conversation is removed. Changes it made to your pages stay.',
			confirmLabel: 'Delete chat', danger: true
		});
		if (!ok) return;
		await api.del(`/chats/${c.id}`).catch((err) => ui.error(err));
		if (chat?.id === c.id) newChat();
		loadList();
	}

	async function answer(a: PermissionAnswer) {
		const c = chat;
		if (!c?.pending || answering) return;
		answering = a;
		scrollDown();
		try {
			const updated = await answerPermission(c, a, onLive);
			if (chat?.id === c.id) chat = updated;
		} catch (e) {
			ui.error(e);
			// The request may have gone stale (answered in another tab): show what the server has.
			api.get<Chat>(`/chats/${c.id}`).then((fresh) => { if (chat?.id === c.id) chat = fresh; }).catch(() => {});
		} finally {
			answering = null;
			live = '';
			scrollDown();
		}
	}

	async function revoke(scope: ChatScope) {
		const c = chat;
		if (!c) return;
		try {
			const updated = await revokeGrant(c, scope);
			if (chat?.id === c.id) chat = updated;
		} catch (e) {
			ui.error(e);
		}
	}

	function keydown(e: KeyboardEvent) {
		if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
			e.preventDefault();
			send();
		}
	}

	function autosize() {
		if (!input) return;
		input.style.height = 'auto';
		input.style.height = Math.min(input.scrollHeight, 220) + 'px';
	}
	$effect(() => {
		void draft;
		autosize();
	});

	function when(iso: string) {
		const d = new Date(iso);
		const today = new Date();
		return d.toDateString() === today.toDateString()
			? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
			: d.toLocaleDateString([], { month: 'short', day: 'numeric' });
	}
</script>

<div class="wrap">
	{#if listOpen}
		<aside class="chats">
			<div class="chats-head">
				<span class="faint">Chats</span>
				<button class="icon-btn" title="New chat" onclick={newChat}><MessageSquarePlus size={15} /></button>
			</div>
			<div class="chat-list">
				{#each chats as c (c.id)}
					<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
					<div class="chat-row" class:active={chat?.id === c.id} onclick={() => goto(`/intelligence?c=${c.id}`)}>
						<span class="truncate">{c.title}</span>
						<span class="when faint">{when(c.updated_at)}</span>
						<button class="icon-btn del" title="Delete chat" onclick={(e) => remove(c, e)}><Trash2 size={13} /></button>
					</div>
				{:else}
					<p class="faint none">Your conversations show up here.</p>
				{/each}
			</div>
		</aside>
	{/if}

	<section class="main">
		<header class="bar">
			<button class="icon-btn" title={listOpen ? 'Hide chats' : 'Show chats'} onclick={() => (listOpen = !listOpen)}><PanelLeft size={15} /></button>
			<span class="title truncate">{chat?.title || 'Intelligence'}</span>
			{#if chat}
				<button class="btn ghost" onclick={newChat}><MessageSquarePlus size={14} />New chat</button>
			{/if}
		</header>

		<div class="scroll" bind:this={scroller}>
			{#if !chat && !sending}
				<div class="hello">
					<div class="mark"><Sparkle size={44} /></div>
					<h1>Intelligence</h1>
					<p class="muted">Ask about your notes, or have it change them: write and reorganise pages, move cards on a board, add calendar events, plan tasks, make flashcards.</p>
					{#if !configured}
						<a class="btn primary" href="/settings?s=ai"><Settings size={14} />Set up an AI provider</a>
					{:else}
						<div class="ideas">
							{#each suggestions as s (s)}
								<button class="idea" onclick={() => send(s)}>{s}</button>
							{/each}
						</div>
					{/if}
				</div>
			{:else}
				<div class="thread-wrap"><ChatThread messages={chat?.messages ?? []} {sending} {pendingText} {live} pending={chat?.pending} granted={chat?.granted} {answering} onanswer={answer} onrevoke={revoke} /></div>
			{/if}
		</div>

		<div class="composer-wrap">
			<div class="composer">
				<textarea
					bind:this={input}
					bind:value={draft}
					rows="1"
					placeholder={chat ? 'Reply…' : 'Ask Intelligence to find or change anything…'}
					onkeydown={keydown}
				></textarea>
				<div class="comp-foot">
					<ModelPicker models={ai.config?.models ?? []} current={effectiveModel} onpick={pickModel} busy={sending} />
					<span class="grow"></span>
					<button class="send" title="Send (Enter)" disabled={!draft.trim() || sending || !!answering} onclick={() => send()}>
						<ArrowUp size={16} strokeWidth={2.25} />
					</button>
				</div>
			</div>
			<p class="note faint">Changes are reversible: edited pages keep version history and deleted pages go to the trash.</p>
		</div>
	</section>
</div>

<style>
	.wrap { display: flex; height: 100%; min-height: 0; }
	.chats { width: 240px; flex: none; display: flex; flex-direction: column; border-right: 1px solid var(--border); background: color-mix(in srgb, var(--bg-side) 60%, var(--bg)); }
	.chats-head { display: flex; align-items: center; justify-content: space-between; height: 40px; padding: 0 8px 0 14px; font-size: 11px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase; }
	.chat-list { flex: 1; overflow-y: auto; padding: 0 6px 12px; }
	.chat-row { display: flex; align-items: center; gap: 6px; height: 32px; padding: 0 4px 0 10px; border-radius: var(--radius-sm); color: var(--text-2); cursor: pointer; }
	.chat-row:hover { background: var(--hover); color: var(--text); }
	.chat-row.active { background: var(--active); color: var(--text); }
	.chat-row .truncate { flex: 1; }
	.when { font-size: 11.5px; }
	.del { width: 22px; height: 22px; display: none; }
	.chat-row:hover .del { display: inline-grid; }
	.chat-row:hover .when { display: none; }
	.none { padding: 8px 10px; font-size: 13px; }

	.main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
	.bar { display: flex; align-items: center; gap: 8px; height: 40px; padding: 0 12px 0 8px; border-bottom: 1px solid var(--border); }
	.bar .title { flex: 1; font-weight: 550; }
	.scroll { flex: 1; overflow-y: auto; }

	.hello { max-width: 620px; margin: 0 auto; padding: 12vh 24px 24px; text-align: center; }
	.mark { display: inline-grid; place-items: center; width: 76px; height: 76px; border-radius: 12px; margin-bottom: 14px;
		background: radial-gradient(circle at 50% 40%, color-mix(in srgb, var(--accent) 22%, transparent), transparent 70%); }
	.mark :global(.sparkle) { animation: breathe 4s var(--ease) infinite; }
	@keyframes breathe { 50% { transform: rotate(45deg) scale(1.06); } }
	.hello h1 { font-size: 28px; font-weight: 650; letter-spacing: -0.02em; margin: 0 0 6px; }
	.hello p { margin: 0 auto 24px; max-width: 480px; line-height: 1.55; }
	.ideas { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; text-align: left; }
	.idea { padding: 10px 12px; border: 1px solid var(--border-strong); border-radius: var(--r-lg); background: var(--surface); color: var(--text-2); line-height: 1.4; transition: border-color .15s var(--ease), color .15s var(--ease), background .15s var(--ease); }
	.idea:hover { color: var(--text); border-color: color-mix(in srgb, var(--accent) 45%, var(--border-strong)); background: color-mix(in srgb, var(--accent) 6%, var(--surface)); }

	.thread-wrap { max-width: 760px; margin: 0 auto; padding: 24px 24px 12px; }

	.composer-wrap { padding: 8px 24px 14px; }
	.composer { max-width: 760px; margin: 0 auto; display: flex; flex-direction: column; gap: 2px; padding: 8px 8px 6px 14px; border: 1px solid var(--border-strong); border-radius: var(--r-lg); background: var(--surface); transition: border-color .15s var(--ease), box-shadow .15s var(--ease); }
	.composer:focus-within { border-color: color-mix(in srgb, var(--accent) 55%, var(--border-strong)); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 12%, transparent); }
	textarea { flex: 1; resize: none; border: 0; outline: none; background: none; color: var(--text); font: inherit; line-height: 1.5; padding: 4px 0; max-height: 220px; }
	.comp-foot { display: flex; align-items: center; gap: 8px; min-width: 0; }
	.grow { flex: 1; }
	.send { flex: none; display: grid; place-items: center; width: 30px; height: 30px; border-radius: var(--r-sm); background: var(--accent); color: var(--on-accent); transition: filter .12s, opacity .12s; }
	.send:hover:not(:disabled) { filter: brightness(1.08); }
	.send:disabled { opacity: 0.35; cursor: default; }
	.note { max-width: 760px; margin: 6px auto 0; font-size: 11.5px; text-align: center; }

	@media (max-width: 720px) {
		.chats { display: none; }
		.ideas { grid-template-columns: 1fr; }
		.thread-wrap, .composer-wrap { padding-left: 14px; padding-right: 14px; }
	}
</style>

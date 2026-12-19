<script lang="ts">
	import { Check, ChevronDown } from '@lucide/svelte';
	import type { AiModel } from './ai.svelte.ts';

	interface Props {
		/** Every saved model; the default is the one marked `default`. */
		models: AiModel[];
		/** The model in effect here (a chat's, an app's, or the workspace default). */
		current: { provider: string; model: string; base_url: string; private_id?: string; name?: string } | null;
		onpick: (m: AiModel) => void;
		busy?: boolean;
		/** An extra action at the foot of the menu, e.g. a separate key for one app. */
		footer?: { label: string; onclick: () => void };
	}
	let { models, current, onpick, busy = false, footer }: Props = $props();

	let open = $state(false);
	let root = $state<HTMLDivElement>();

	const same = (m: AiModel) =>
		!!current && (m.private
			? current.provider === 'private' && m.private_id === current.private_id
			: m.provider === current.provider && m.model === current.model && m.base_url === current.base_url);
	let shown = $derived(current?.name || current?.model || models.find(same)?.name || (current?.provider === 'private' ? 'Private model' : '') || 'Choose a model');

	function choose(m: AiModel) {
		if (!m.ready || busy) return;
		open = false;
		onpick(m);
	}
</script>

<svelte:window
	onkeydown={(e) => { if (e.key === 'Escape') open = false; }}
	onclick={(e) => { if (open && root && !root.contains(e.target as Node)) open = false; }}
/>

<div class="picker" bind:this={root}>
	<button class="trigger" type="button" aria-haspopup="listbox" aria-expanded={open} title="The model this chat uses"
		disabled={busy} onclick={() => (open = !open)}>
		<span class="name truncate">{shown}</span>
		<ChevronDown size={12} strokeWidth={2} />
	</button>
	{#if open}
		<div class="menu" role="listbox" aria-label="Models">
			{#each models as m (m.id)}
				<button class="opt" type="button" role="option" aria-selected={same(m)} disabled={!m.ready}
					onclick={() => choose(m)}>
					<span class="tick">{#if same(m)}<Check size={13} strokeWidth={2.25} />{/if}</span>
					<span class="text">
						<span class="mname truncate">{m.name || m.model}</span>
						<span class="meta truncate">{m.label}{m.private && m.model ? ` · ${m.model}` : ''}{m.default ? ' · default' : ''}{m.ready ? '' : ' · needs an API key'}</span>
					</span>
				</button>
			{:else}
				<p class="empty">No models yet.</p>
			{/each}
			<div class="foot">
				<a href="/settings?s=ai" onclick={() => (open = false)}>Manage models</a>
				{#if models.some((m) => m.private)}<a href="/settings?s=mail#private" onclick={() => (open = false)}>Private models</a>{/if}
				{#if footer}
					<button type="button" class="link" onclick={() => { open = false; footer.onclick(); }}>{footer.label}</button>
				{/if}
			</div>
		</div>
	{/if}
</div>

<style>
	.picker { position: relative; display: inline-flex; min-width: 0; max-width: 100%; }
	.trigger { display: inline-flex; align-items: center; gap: 4px; max-width: 220px; height: 26px; padding: 0 7px; border: 0; border-radius: var(--r-sm); background: none; color: var(--text-3); font-size: 12.5px; transition: background .12s, color .12s; }
	.trigger:hover:not(:disabled), .trigger[aria-expanded='true'] { background: var(--hover); color: var(--text-2); }
	.trigger:disabled { opacity: 0.5; cursor: default; }
	.name { min-width: 0; }
	.menu { position: absolute; left: 0; bottom: calc(100% + 6px); z-index: 30; width: min(300px, calc(100vw - 32px)); max-height: 340px; overflow-y: auto; padding: 6px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface); box-shadow: var(--shadow); }
	.opt { display: flex; align-items: center; gap: 6px; width: 100%; padding: 7px 8px; border: 0; border-radius: var(--r-sm); background: none; text-align: left; color: var(--text-2); }
	.opt:hover:not(:disabled) { background: var(--hover); color: var(--text); }
	.opt[aria-selected='true'] { color: var(--text); }
	.opt:disabled { opacity: 0.5; cursor: default; }
	.tick { flex: none; display: grid; place-items: center; width: 14px; color: var(--accent); }
	.text { display: flex; flex-direction: column; min-width: 0; }
	.mname { font-size: 13px; }
	.meta { font-size: 11.5px; color: var(--text-3); }
	.empty { margin: 8px; font-size: 12.5px; color: var(--text-3); }
	.foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 4px; padding: 6px 8px 2px; border-top: 1px solid var(--border); font-size: 12px; }
	.foot a, .link { border: 0; background: none; color: var(--text-2); padding: 0; }
	.foot a:hover, .link:hover { color: var(--text); text-decoration: underline; }
</style>

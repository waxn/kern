<script lang="ts">
	import { onMount } from 'svelte';
	import { api } from '#lib/api.ts';
	import Toggle from '#lib/auth/Toggle.svelte';
	import AddressesForm, { addressesFor, layoutOf, type Layout, type Part } from './AddressesForm.svelte';
	import { session } from '#lib/state/session.svelte.ts';
	import { ui } from '#lib/state/ui.svelte.ts';

	interface Cfg { site_name: string; landing_enabled: boolean; signup_mode: 'closed' | 'approval' | 'open'; allow_git: boolean; allow_mail: boolean; allow_local_mail: boolean; allow_local_git_remotes: boolean; allow_local_ai: boolean; apps_access: 'off' | 'admins' | 'everyone'; addresses: Partial<Record<Part, string>> }
	let cfg = $state<Cfg | null>(null);
	let name = $state('');
	let addrs = $state<Partial<Record<Part, string>>>({});
	let layout = $state<Layout>('one');
	const addrsChanged = $derived(!!cfg && JSON.stringify(addressesFor(layout, addrs)) !== JSON.stringify(addressesFor(layoutOf(cfg.addresses), cfg.addresses ?? {})));
	async function saveAddresses() {
		const next = addressesFor(layout, addrs);
		const msg = layout === 'four'
			? `Switch to four addresses? You then sign in on ${next.home}, and notes, mail and apps open on their own addresses. Make sure your proxy or tunnel already sends each address to its port.`
			: layout === 'apps'
				? `Use ${next.home} for Kern and ${next.apps} for apps? Make sure your proxy or tunnel sends ${next.home} to port 8420 and ${next.apps} to port 8424.`
				: 'Go back to one address for everything, apps included? Open Kern on its home port afterwards.';
		if (!confirm(msg)) return;
		await save({ addresses: next });
		if (cfg) {
			addrs = { ...(cfg.addresses ?? {}) };
			layout = layoutOf(cfg.addresses);
		}
		location.assign(next.home ? next.home + '/settings?s=server' : location.href);
	}

	onMount(async () => {
		try {
			cfg = await api.get<Cfg>('/admin/site');
			name = cfg.site_name;
			addrs = { ...(cfg.addresses ?? {}) };
			layout = layoutOf(cfg.addresses);
		} catch (e) {
			ui.error(e);
		}
	});

	async function save(patch: Partial<Cfg>) {
		try {
			cfg = await api.patch<Cfg>('/admin/site', patch);
			if (session.site) session.site = { ...session.site, ...cfg, apps: cfg.apps_access === 'everyone' || (cfg.apps_access === 'admins' && !!session.user?.is_admin) };
		} catch (e) {
			ui.error(e);
		}
	}
</script>

{#if cfg}
	<p class="lede">These apply to the whole server. Only administrators can see this page.</p>
	<div class="group">
		<div class="item">
			<div><b>Server name</b><span>Shown on the sign-in and landing pages.</span></div>
			<div class="row"><input class="input wide" bind:value={name} maxlength="60" /><button class="btn" disabled={name.trim() === cfg.site_name || !name.trim()} onclick={() => save({ site_name: name })}>Save</button></div>
		</div>
		<div class="item">
			<div><b>Public landing page</b><span>When on, people who are not signed in see the landing page at <code>/</code>. When off they go straight to sign in.</span></div>
			<Toggle checked={cfg.landing_enabled} label="Public landing page" onchange={(v) => save({ landing_enabled: v })} />
		</div>
		<div class="item">
			<div><b>Sign-ups</b><span>Who may create an account on their own. Administrators can always add people under Users.</span></div>
			<div class="seg">
				{#each [['closed', 'Invite only'], ['approval', 'Needs approval'], ['open', 'Open']] as [v, label] (v)}
					<button class:on={cfg.signup_mode === v} onclick={() => save({ signup_mode: v as Cfg['signup_mode'] })}>{label}</button>
				{/each}
			</div>
		</div>
		<div class="item">
			<div><b>Git hosting</b><span>Let people host repositories and push to them over HTTP. Turning it off also blocks git clients.</span></div>
			<Toggle checked={cfg.allow_git} label="Git hosting" onchange={(v) => save({ allow_git: v })} />
		</div>
		<div class="item">
			<div><b>Apps</b><span>Who may create apps: programs that run on this server, each at its own path (<code>/&lt;name&gt;/</code>). An app runs code on the server and in the browser of whoever opens it. On one address it shares Kern's address, so it can act as that person; with separate addresses (below) it can't reach notes or mail. Give this only to people you trust. Needs the <code>apps</code> service in docker-compose.yml.</span></div>
			<div class="seg">
				{#each [['off', 'Off'], ['admins', 'Administrators'], ['everyone', 'Everyone']] as [v, label] (v)}
					<button class:on={cfg.apps_access === v} onclick={() => save({ apps_access: v as Cfg['apps_access'] })}>{label}</button>
				{/each}
			</div>
		</div>
		<div class="item">
			<div><b>Mail</b><span>Let people connect their own mailbox (Settings → Mail). It needs two-factor sign-in, and the <code>mail</code> service in docker-compose.yml does the syncing.</span></div>
			<Toggle checked={cfg.allow_mail} label="Mail" onchange={(v) => save({ allow_mail: v })} />
		</div>
		<div class="item">
			<div><b>Mail servers on the local network</b><span>Off: mail servers must have public addresses, so nobody can point Kern at machines on your private network. Turn on only to use a mail server you run at home.</span></div>
			<Toggle checked={cfg.allow_local_mail} label="Local mail servers" onchange={(v) => save({ allow_local_mail: v })} />
		</div>
		<div class="item">
			<div><b>Git mirrors, webhooks and S3 on the local network</b><span>Off: push mirrors, webhooks and S3 backups may only reach public addresses, so nobody can point Kern at machines on your private network. Turn on to mirror to, notify or back up to a server you run at home.</span></div>
			<Toggle checked={cfg.allow_local_git_remotes} label="Local git remotes, webhooks and S3" onchange={(v) => save({ allow_local_git_remotes: v })} />
		</div>
		<div class="item">
			<div><b>AI models on the local network</b><span>On: people can point Intelligence at a model server on your network (Ollama, LM Studio). Off: AI addresses must be public, so nobody can use Kern to probe machines on your private network.</span></div>
			<Toggle checked={cfg.allow_local_ai ?? true} label="Local AI model servers" onchange={(v) => save({ allow_local_ai: v })} />
		</div>
	</div>
	<div class="group addresses" id="addresses">
		<div class="item col">
			<div><b>Addresses</b><span>Where Kern and its apps answer. Apps on an address of their own keeps an app's code away from your notes and mail. Stored on this server only.</span></div>
			<AddressesForm bind:value={addrs} bind:layout />
			<div class="row"><button class="btn primary" disabled={!addrsChanged} onclick={saveAddresses}>Save addresses</button></div>
		</div>
	</div>
{:else}
	<p class="lede">Loading…</p>
{/if}

<style>
	.group { border: 1px solid var(--border); border-radius: var(--r-sm); margin-bottom: 8px; }
	.item { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 10px 14px; border-top: 1px solid var(--border); flex-wrap: wrap; }
	.item:first-child { border-top: 0; }
	.item > div:first-child { flex: 1; min-width: 220px; }
	.item b { display: block; font-weight: 550; }
	.item span { color: var(--text-3); font-size: 12.5px; }
	.row { display: flex; gap: 6px; }
	.item.col { flex-direction: column; align-items: stretch; }
	.addresses :global(.choices) { margin-top: 8px; }
	.wide { width: min(260px, 100%); }
	.seg { display: flex; padding: 2px; border-radius: var(--r-sm); background: var(--surface-2); }
	.seg button { padding: 3px 11px; border-radius: var(--r-xs); color: var(--text-2); }
	.seg button.on { background: var(--bg); color: var(--text); box-shadow: 0 0 0 1px var(--border-strong); }
	code { font-family: var(--font-mono); font-size: 0.9em; background: var(--code-bg); padding: 0 4px; border-radius: var(--r-xs); }
</style>

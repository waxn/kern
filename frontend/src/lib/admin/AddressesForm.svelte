<script lang="ts">
	// One address for everything, or four: home (search and the day), notes, mail and apps, each on its own
	// origin so a page or app on one can't reach the others (backend/accounts/site.py, README "Separate
	// addresses"). Used by the setup wizard and Settings → Server. Addresses are only ever stored on this
	// server, never in Kern's files.
	import { Check, CircleAlert, Loader } from '@lucide/svelte';

	type Part = 'home' | 'notes' | 'mail' | 'apps';
	let { value = $bindable({}), separate = $bindable(false) }: { value: Partial<Record<Part, string>>; separate: boolean } = $props();

	const PARTS: { id: Part; label: string; port: number; text: string }[] = [
		{ id: 'home', label: 'Home', port: 8420, text: 'Search, today and sign-in' },
		{ id: 'notes', label: 'Notes', port: 8422, text: 'Pages, files, tasks, git, settings' },
		{ id: 'mail', label: 'Mail', port: 8423, text: 'Mail only' },
		{ id: 'apps', label: 'Apps', port: 8424, text: 'Apps people build here, and nothing else' }
	];

	/** kern.example.com → kernnotes.example.com and so on; nothing for an IP address or a bare name. */
	function suggest(): Partial<Record<Part, string>> {
		const { protocol, hostname, port } = location;
		const labels = hostname.split('.');
		if (labels.length < 2 || /^[\d.]+$/.test(hostname) || hostname.includes(':')) return {};
		const [first, ...rest] = labels;
		const tail = rest.join('.') + (port ? `:${port}` : '');
		const at = (sub: string) => `${protocol}//${sub}.${tail}`;
		return { home: `${protocol}//${hostname}${port ? `:${port}` : ''}`, notes: at(first + 'notes'), mail: at(first + 'mail'), apps: at(first + 'apps') };
	}

	function choose(on: boolean) {
		separate = on;
		if (on && !PARTS.some((p) => value[p.id])) value = suggest();
	}

	// ----- the live check: each address's /api/health says which port (part of Kern) answered.
	let checks = $state<Partial<Record<Part, string>>>({});
	let timer: ReturnType<typeof setTimeout> | undefined;
	$effect(() => {
		const snapshot = separate ? PARTS.map((p) => [p.id, (value[p.id] ?? '').trim()] as const) : [];
		clearTimeout(timer);
		if (!separate) return;
		timer = setTimeout(() => snapshot.forEach(([id, url]) => check(id, url)), 500);
	});
	async function check(id: Part, url: string) {
		if (!url) return void (checks[id] = undefined);
		let origin: string;
		try {
			const u = new URL(/^[a-z]+:\/\//i.test(url) ? url : `https://${url}`);
			if (u.pathname !== '/' || u.search || u.hash) return void (checks[id] = 'Just the address: no path after it.');
			origin = u.origin;
		} catch {
			return void (checks[id] = 'Not an address.');
		}
		checks[id] = 'wait';
		try {
			if (id === 'apps') {
				// The apps port serves nothing of Kern's, so it can't say which port it is: check it answers.
				await fetch(origin + '/', { mode: 'no-cors', credentials: 'omit', cache: 'no-store' });
				checks[id] = 'ok';
				return;
			}
			const r = await fetch(origin + '/api/health', { mode: 'cors', credentials: 'omit', cache: 'no-store' });
			const j = await r.json();
			checks[id] = j.port_surface === id ? 'ok' : j.port_surface ? `This address reaches the ${j.port_surface} port, not ${id}.` : 'This address reaches Kern, but not through its own port.';
		} catch {
			checks[id] = 'Not reachable yet (DNS, the proxy or the tunnel may still need setting up).';
		}
	}
	const dupes = $derived.by(() => {
		const seen = new Map<string, number>();
		for (const p of PARTS) {
			const v = (value[p.id] ?? '').trim().toLowerCase().replace(/\/+$/, '');
			if (v) seen.set(v, (seen.get(v) ?? 0) + 1);
		}
		return [...seen.values()].some((n) => n > 1);
	});
</script>

<div class="choices">
	<button type="button" class="choice" class:on={!separate} onclick={() => choose(false)}>
		<span><b>One address</b><small>Everything on one address, as before. Simplest; apps share Kern's address.</small></span><i class="radio"></i>
	</button>
	<button type="button" class="choice" class:on={separate} onclick={() => choose(true)}>
		<span><b>Separate addresses</b><small>Home, notes, mail and apps each on its own address. An app can't reach your mail or notes, and you sign in once on home.</small></span><i class="radio"></i>
	</button>
</div>

{#if separate}
	<p class="help">Point each address at its port on this machine in your reverse proxy or tunnel (for example Pangolin, nginx or Traefik), each as its own site. The ports are the defaults; <code>.env</code> can change them.</p>
	<div class="parts">
		{#each PARTS as p (p.id)}
			<label class="part">
				<span class="name"><b>{p.label}</b><small>port {p.port} · {p.text}</small></span>
				<span class="field">
					<input class="input" bind:value={value[p.id]} placeholder="https://{p.id}.example.com" spellcheck="false" autocapitalize="none" inputmode="url" />
					<span class="state" title={typeof checks[p.id] === 'string' && checks[p.id]!.length > 4 ? checks[p.id] : ''}>
						{#if checks[p.id] === 'wait'}<Loader size={14} class="spin" />{:else if checks[p.id] === 'ok'}<Check size={14} />{:else if checks[p.id]}<CircleAlert size={14} />{/if}
					</span>
				</span>
				{#if checks[p.id] && checks[p.id] !== 'ok' && checks[p.id] !== 'wait'}<small class="warn">{checks[p.id]}</small>{/if}
			</label>
		{/each}
	</div>
	{#if dupes}<p class="warn">Each part needs an address of its own.</p>{/if}
	<p class="help">You can save before every address answers (new DNS names take a while). If an address turns out wrong, change it here, or on the server run <code>docker compose exec backend python manage.py kern_addresses --clear</code>.</p>
{/if}

<style>
	.choices { display: flex; flex-direction: column; gap: 6px; margin-bottom: 12px; }
	.choice { display: flex; align-items: center; gap: 12px; text-align: left; padding: 10px 12px; border: 1px solid var(--border); border-radius: var(--radius); }
	.choice.on { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent); }
	.choice span { flex: 1; display: flex; flex-direction: column; gap: 2px; }
	.choice small { color: var(--text-3); font-size: 12.5px; }
	.radio { width: 14px; height: 14px; border-radius: 50%; border: 1.5px solid var(--border-strong); flex: none; }
	.choice.on .radio { border: 4px solid var(--accent); }
	.help { color: var(--text-3); font-size: 12.5px; margin: 8px 0; }
	.parts { display: flex; flex-direction: column; gap: 10px; }
	.part { display: grid; grid-template-columns: minmax(140px, 1fr) 2fr; gap: 4px 12px; align-items: center; }
	.name { display: flex; flex-direction: column; }
	.name small { color: var(--text-3); font-size: 11.5px; }
	.field { display: flex; align-items: center; gap: 6px; }
	.field input { flex: 1; min-width: 0; }
	.state { width: 16px; display: grid; place-items: center; color: var(--text-3); }
	.warn { grid-column: 2; color: var(--danger); font-size: 12px; margin: 0; }
	p.warn { margin: 8px 0; }
	code { font-family: var(--font-mono); font-size: 0.9em; background: var(--code-bg); padding: 0 4px; border-radius: var(--r-xs); overflow-wrap: anywhere; }
	@media (max-width: 520px) { .part { grid-template-columns: 1fr; } .warn { grid-column: 1; } }
</style>

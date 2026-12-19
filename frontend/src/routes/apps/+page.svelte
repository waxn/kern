<script lang="ts">
	import { appUrl } from '#lib/state/surface.ts';
	import { ArrowUpRight, Cpu, GitCommitHorizontal, Lock, Globe, Users, MemoryStick, Play, Plus, Search, Square, TriangleAlert } from '@lucide/svelte';
	import PartMark from '#lib/components/PartMark.svelte';
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { api } from '#lib/api.ts';
	import Sparkle from '#lib/ai/Sparkle.svelte';
	import NewAppDialog from '#lib/apps/NewAppDialog.svelte';
	import { appsApi, RUNTIME_LABEL, uptime, view, type App, type Starter } from '#lib/apps/types.ts';
	import { session } from '#lib/state/session.svelte.ts';
	import { open } from '#lib/state/tabs.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { fileSize, relTime } from '#lib/util.ts';

	let apps = $state<App[]>([]);
	let worker = $state(true);
	let isolated = $state(true);
	let loaded = $state(false);
	let q = $state('');
	let dialog = $state<{ start: 'ai' | 'template' | null; template?: string } | null>(null);
	let starters = $state<Starter[]>([]);

	async function load() {
		try {
			const r = await appsApi.list();
			apps = r.apps;
			worker = r.worker;
			isolated = r.isolated;
		} catch (e) {
			if (!loaded) ui.error(e);
		}
		loaded = true;
	}

	onMount(() => {
		load();
		api.get<Starter[]>('/apps/templates').then((s) => (starters = s)).catch(() => {});
		const t = setInterval(() => document.visibilityState === 'visible' && load(), 4000);
		return () => clearInterval(t);
	});

	// Status first (as hosting dashboards do): a count per state that doubles as a filter.
	type Filter = 'all' | 'ok' | 'bad' | 'off';
	let filter = $state<Filter>('all');
	// While the apps service is down the banner says so once; each row keeps its last known state, greyed.
	const LAST: Record<string, string> = { running: 'Was running', stopped: 'Stopped', failed: 'Failed', crashed: 'Crashed', building: 'Was building', starting: 'Was starting' };
	function rowView(a: App) {
		if (worker) return view(a, true);
		return { label: 'Offline', tone: 'off' as const, detail: LAST[a.state] ?? 'Not deployed' };
	}
	const tone = (a: App) => rowView(a).tone;
	let counts = $derived({
		all: apps.length,
		ok: apps.filter((a) => tone(a) === 'ok' || tone(a) === 'busy').length,
		bad: apps.filter((a) => tone(a) === 'bad').length,
		off: apps.filter((a) => tone(a) === 'off').length
	});
	const FILTERS: [Filter, string][] = [['all', 'All'], ['ok', 'Running'], ['bad', 'Needs attention'], ['off', 'Stopped']];
	$effect(() => {
		if (filter !== 'all' && !counts[filter]) filter = 'all';
	});
	let shown = $derived(
		apps.filter((a) => {
			const t = tone(a);
			if (filter === 'ok' && t !== 'ok' && t !== 'busy') return false;
			if (filter !== 'all' && filter !== 'ok' && t !== filter) return false;
			return !q || (a.name + ' ' + a.slug + ' ' + a.description).toLowerCase().includes(q.toLowerCase());
		})
	);

	async function toggle(a: App, e: MouseEvent) {
		e.stopPropagation();
		try {
			const r = await appsApi.action(a.slug, a.enabled ? 'stop' : 'start');
			apps = apps.map((x) => (x.id === r.id ? { ...x, ...r } : x));
			ui.toast(a.enabled ? `Stopping ${a.name}` : `Starting ${a.name}`);
			setTimeout(load, 1200);
		} catch (err) {
			ui.error(err);
		}
	}

	function created(a: App, kind: string) {
		dialog = null;
		goto(`/apps/${a.slug}${kind === 'ai' ? '?tab=build' : ''}`);
	}

	const ACCESS_ICON = { private: Lock, users: Users, public: Globe };
</script>

<div class="page-scroll">
	<div class="page wide">
		<header class="titlebar">
			<PartMark part="apps" size={36} />
			<div class="tt"><h1>Apps</h1><p>Small programs that run on this server, each at its own address.</p></div>
			{#if session.site?.apps}
				<div class="topacts">
					<button class="btn" onclick={() => (dialog = { start: 'ai' })}><Sparkle size={14} />Build with AI</button>
					<button class="btn primary" onclick={() => (dialog = { start: null })}><Plus size={15} />New app</button>
				</div>
			{/if}
		</header>

		{#if !session.site?.apps}
			<div class="empty"><b>Apps are turned off for your account</b>An administrator can turn them on in Settings → Server.</div>
		{:else}
			{#if loaded && !worker}
				<div class="banner bad" role="alert">
					<TriangleAlert size={16} />
					<div><b>The apps service is not running.</b> Apps can be set up, but nothing starts until it runs: <code>docker compose up -d apps</code>.</div>
				</div>
			{:else if loaded && !isolated && apps.length}
				<div class="banner">
					<TriangleAlert size={16} />
					<div><b>Apps are not isolated here.</b> They run as the same user as Kern and can read its files. In Docker every app gets a user of its own.</div>
				</div>
			{/if}

			{#if apps.length}
				<div class="toolbar">
					{#if worker}<div class="filters" role="tablist" aria-label="Show apps">
						{#each FILTERS as [f, label] (f)}
							{#if f === 'all' || counts[f]}
								<button role="tab" aria-selected={filter === f} class:on={filter === f} class="f-{f}" onclick={() => (filter = f)}>
									{#if f !== 'all'}<i class="dot {f}" aria-hidden="true"></i>{/if}{label}<span class="n">{counts[f]}</span>
								</button>
							{/if}
						{/each}
					</div>{/if}
					<span class="grow"></span>
					{#if apps.length > 3}
						<label class="search"><Search size={15} /><input bind:value={q} placeholder="Filter apps" aria-label="Filter apps" /></label>
					{/if}
				</div>
			{/if}

			{#if shown.length}
				<div class="list" role="list">
					{#each shown as a (a.id)}
						{@const v = rowView(a)}
						{@const AccessIcon = ACCESS_ICON[a.access]}
						{@const dep = a.latest ?? a.live}
						<!-- svelte-ignore a11y_no_noninteractive_element_interactions, a11y_click_events_have_key_events (the name link is the keyboard way in) -->
						<div class="row" role="listitem" onclick={(e) => open(`/apps/${a.slug}`, e)}>
							<span class="tile" style={a.color ? `--app: var(--c-${a.color})` : ''}>{a.icon || '◇'}</span>
							<div class="who">
								<a class="name" href="/apps/{a.slug}" onclick={(e) => { e.preventDefault(); e.stopPropagation(); open(`/apps/${a.slug}`, e); }}>{a.name}</a>
								<span class="desc truncate">{a.description || a.path}</span>
							</div>
							<div class="status {v.tone}" title={v.detail || v.label}>
								<span class="lbl"><i aria-hidden="true"></i>{v.label}</span>
								<small class="truncate">{#if v.tone === 'ok' && a.metrics?.running && a.metrics.pid}up {uptime(a.metrics.uptime)}{:else if v.detail}{v.detail}{:else if a.state_at}{relTime(a.state_at)}{/if}</small>
							</div>
							<div class="deploy">
								{#if dep}
									<span class="dl" title={dep.subject}><GitCommitHorizontal size={13} /><span class="truncate">{dep.short || `#${dep.number}`} · {dep.subject || 'Deploy #' + dep.number}</span></span>
									<small class="truncate">{relTime(dep.finished ?? dep.created)}{dep.who ? ` · ${dep.who}` : ''}</small>
								{:else}<small>Never deployed</small>{/if}
							</div>
							<div class="res">
								{#if a.metrics?.running && a.metrics.pid}
									<span title="CPU"><Cpu size={12} />{a.metrics.cpu.toFixed(0)}%</span>
									<span title="Memory"><MemoryStick size={12} />{fileSize(a.metrics.rss)}</span>
								{/if}
								<span title="Who can open it"><AccessIcon size={12} />{a.access === 'private' ? 'Only you' : a.access === 'users' ? 'Signed in' : 'Public'}</span>
							</div>
							<div class="acts">
								<a class="icon-btn" href={appUrl(a.path)} target="_blank" rel="noopener" onclick={(e) => e.stopPropagation()} title="Open {a.path} in a new tab" aria-label="Open {a.name}"><ArrowUpRight size={16} /></a>
								<button class="icon-btn" title={a.enabled ? 'Stop' : 'Start'} aria-label="{a.enabled ? 'Stop' : 'Start'} {a.name}" onclick={(e) => toggle(a, e)}>
									{#if a.enabled}<Square size={14} />{:else}<Play size={14} />{/if}
								</button>
							</div>
						</div>
					{/each}
				</div>
			{:else if loaded && (q || filter !== 'all')}
				<div class="empty"><b>No apps match</b>Try another filter.</div>
			{:else if loaded}
				<div class="start">
					<button class="hero" onclick={() => (dialog = { start: 'ai' })}>
						<span class="hi"><Sparkle size={24} /></span>
						<span><b>Describe an app and let AI build it</b><span>“Log the weights of my chickens every week, with a chart for each.” It writes the code, deploys it and checks it works.</span></span>
					</button>
					<h2 class="section-title">Or start from a template</h2>
					<div class="tpls">
						{#each starters as s (s.key)}
							<button class="tpl" onclick={() => (dialog = { start: 'template', template: s.key })}>
								<span class="emoji">{s.icon}</span><b>{s.name}</b><span>{s.description}</span>
							</button>
						{/each}
					</div>
					<p class="faint hint">You can also deploy one of your <a href="/git" onclick={(e) => { e.preventDefault(); open('/git', e); }}>git repositories</a> or any git URL with <b>New app</b>.</p>
				</div>
			{/if}
		{/if}
	</div>
</div>

{#if dialog}
	<NewAppDialog start={dialog.start} template={dialog.template} onclose={() => (dialog = null)} oncreated={created} />
{/if}

<style>
	.wide { max-width: 1120px; }
	.grow { flex: 1; }
	.titlebar { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; margin-bottom: 22px; }
	.tt { flex: 1 1 240px; min-width: 0; }
	.topacts { display: flex; gap: 8px; flex: none; }
	.tt h1 { margin: 0; line-height: 1.15; }
	.tt p { margin: 2px 0 0; font-size: 13.5px; color: var(--text-2); }
	.banner { display: flex; gap: 10px; align-items: flex-start; padding: 12px 14px; margin-bottom: 16px; border-radius: var(--r-lg); background: color-mix(in srgb, var(--c-yellow) 10%, var(--surface)); color: var(--text-2); font-size: 13px; }
	.banner :global(svg) { flex: none; margin-top: 1px; color: var(--c-yellow); }
	.banner b { color: var(--text); font-weight: 600; }
	.banner.bad { background: color-mix(in srgb, var(--danger) 10%, var(--surface)); }
	.banner.bad :global(svg) { color: var(--danger); }
	.banner code { font: 12px var(--font-mono); }

	.toolbar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
	.filters { display: flex; gap: 6px; flex-wrap: wrap; }
	.filters button { display: inline-flex; align-items: center; gap: 7px; height: 32px; padding: 0 12px; border-radius: var(--r-full); border: 1px solid var(--border); font-size: 13px; color: var(--text-2); }
	.filters button:hover { color: var(--text); background: var(--hover); }
	.filters button.on { color: var(--text); background: var(--active); border-color: transparent; font-weight: 500; }
	.filters .n { font-size: 12px; color: var(--text-3); font-variant-numeric: tabular-nums; }
	.dot { width: 8px; height: 8px; border-radius: 50%; background: var(--text-3); }
	.dot.ok { background: var(--c-green); }
	.dot.bad { background: var(--danger); }
	.search { display: flex; align-items: center; gap: 8px; width: min(260px, 100%); height: 34px; padding: 0 12px; border-radius: var(--r-full); background: var(--pane-sunken, var(--surface-2)); color: var(--text-3); }
	.search input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; color: var(--text); font-size: 13.5px; }

	/* One row per app: identity, then status, last deploy, resources and actions, as hosting dashboards
	   list projects. Columns drop out as the pane narrows (container queries). */
	.list { container-type: inline-size; border-radius: var(--r-lg); background: var(--surface); border: 1px solid var(--pane-border, var(--border)); overflow: hidden; }
	.row { display: grid; grid-template-columns: 40px minmax(140px, 1.3fr) minmax(110px, 0.9fr) minmax(130px, 1.1fr) minmax(90px, auto) auto; align-items: center; gap: 16px; padding: 12px 14px 12px 16px; cursor: pointer; }
	.row + .row { border-top: 1px solid var(--border); }
	.row:hover { background: var(--hover); }
	.tile { width: 40px; height: 40px; border-radius: var(--r-md); display: grid; place-items: center; font-size: 21px; background: color-mix(in srgb, var(--app, var(--part-apps)) 16%, var(--surface-2)); }
	.who { display: flex; flex-direction: column; min-width: 0; }
	.name { font-size: 14.5px; font-weight: 600; color: var(--text); text-decoration: none; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
	.name:hover { text-decoration: underline; }
	.desc { font-size: 12.5px; color: var(--text-2); }
	.status, .deploy { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
	.lbl { display: inline-flex; align-items: center; gap: 7px; font-size: 13px; font-weight: 500; color: var(--text); }
	.status i { width: 8px; height: 8px; border-radius: 50%; background: var(--text-3); flex: none; }
	.status.ok i { background: var(--c-green); box-shadow: 0 0 0 3px color-mix(in srgb, var(--c-green) 22%, transparent); }
	.status.busy i { background: var(--c-yellow); animation: pulse 1.2s ease-in-out infinite; }
	.status.bad .lbl { color: var(--danger); }
	.status.bad i { background: var(--danger); }
	.status.off .lbl { color: var(--text-2); }
	small { font-size: 12px; color: var(--text-3); }
	.dl { display: flex; align-items: center; gap: 5px; font-size: 12.5px; color: var(--text-2); min-width: 0; }
	.dl > :global(svg) { flex: none; color: var(--text-3); }
	.res { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 2px 10px; font-size: 12px; color: var(--text-3); }
	.res span { display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
	.acts { display: flex; gap: 2px; }
	.acts .icon-btn { width: 32px; height: 32px; border-radius: 50%; }
	@keyframes pulse { 50% { opacity: 0.35; } }
	@container (max-width: 820px) { .row { grid-template-columns: 40px minmax(0, 1.3fr) minmax(100px, 0.9fr) minmax(0, 1.1fr) auto; } .res { display: none; } }
	@container (max-width: 600px) { .row { grid-template-columns: 40px minmax(0, 1.4fr) minmax(100px, 1fr) auto; } .deploy { display: none; } }
	@container (max-width: 480px) {
		.row { grid-template-columns: 40px minmax(0, 1fr) auto; gap: 2px 12px; }
		.tile { grid-column: 1; grid-row: 1 / 3; }
		.who { grid-column: 2; grid-row: 1; }
		.status { grid-column: 2; grid-row: 2; }
		.status small { display: none; }
		.acts { grid-column: 3; grid-row: 1 / 3; }
	}
	@media (max-width: 600px) { .toolbar .grow { display: none; } .search { width: 100%; } }

	.start { display: flex; flex-direction: column; }
	.hero { display: flex; gap: 16px; align-items: center; text-align: left; padding: 20px 22px; border-radius: var(--r-lg); background: color-mix(in srgb, var(--part-apps) 10%, var(--surface)); color: var(--text-2); font-size: 13.5px; line-height: 1.45; transition: background 0.15s; }
	.hero:hover { background: color-mix(in srgb, var(--part-apps) 15%, var(--surface)); }
	.hero b { display: block; font-size: 16px; color: var(--text); font-weight: 600; margin-bottom: 3px; }
	.hi { flex: none; width: 48px; height: 48px; border-radius: var(--r-lg); display: grid; place-items: center; color: var(--part-apps); background: color-mix(in srgb, var(--part-apps) 16%, transparent); }
	.start .section-title { margin: 26px 0 10px; }
	.tpls { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; }
	.tpl { display: flex; flex-direction: column; gap: 4px; text-align: left; padding: 16px; border-radius: var(--r-lg); background: var(--surface); border: 1px solid var(--pane-border, var(--border)); font-size: 12.5px; color: var(--text-2); line-height: 1.45; }
	.tpl:hover { background: var(--surface-2); }
	.tpl b { font-size: 14px; color: var(--text); font-weight: 600; }
	.tpl .emoji { font-size: 24px; margin-bottom: 6px; }
	.hint { margin: 18px 0 0; font-size: 12.5px; }
	.hint a { color: var(--accent); }
	@media (prefers-reduced-motion: reduce) { .status.busy i { animation: none; } }
</style>

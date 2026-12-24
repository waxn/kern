<script lang="ts">
	import { CloudUpload, Copy, Download, KeyRound, RefreshCw, TriangleAlert } from '@lucide/svelte';
	import { onDestroy, onMount } from 'svelte';
	import { api } from '#lib/api.ts';
	import { ui } from '#lib/state/ui.svelte.ts';
	import { fileSize, fullDate } from '#lib/util.ts';

	/** Encrypted copies of backups on S3 (backend/notes/offsite.py). */
	interface Status {
		configured: boolean; enabled: boolean; has_secret: boolean; needs_confirm: boolean;
		endpoint: string; region: string; bucket: string; prefix: string; keep: number; access_key?: string; pending?: string;
		sync: { running: boolean; state?: string; name?: string; size?: number; ok_at?: string; error?: string; warning?: string };
		fetch: { running: boolean; state?: string; name?: string; local?: string; error?: string };
		recovery_key?: string | null;
	}
	/** auto: the daily backup is on. onfetched: a copy was brought back into the list of backups. */
	let { auto, onfetched }: { auto: boolean; onfetched: () => void } = $props();

	let st = $state<Status | null>(null);
	let editing = $state(false);
	let form = $state({ endpoint: '', region: '', bucket: '', prefix: '', access_key: '', secret_key: '', keep: 30, recovery_key: '' });
	let haveKey = $state(false);
	let busy = $state('');
	let error = $state('');
	/** Shown once; the server doesn't keep it. */
	let newKey = $state('');
	let saved = $state(false);
	let copies = $state<{ name: string; size: number; kind: string; created_at: string }[] | null>(null);
	let picked = $state('');
	let openKey = $state('');
	let timer: ReturnType<typeof setTimeout> | undefined;

	onMount(load);

	/** A backup was just made: show how its upload goes. */
	export function refresh() {
		if (st?.enabled) setTimeout(load, 700);
	}
	onDestroy(() => clearTimeout(timer));

	async function load() {
		try {
			take(await api.get<Status>('/backups/s3'));
		} catch {
			/* offline */
		}
	}

	/** Show the new state, and look again soon while something is running. */
	function take(next: Status) {
		const wasFetching = st?.fetch.running;
		const wasSending = st?.sync.running;
		st = next;
		if (wasFetching && !next.fetch.running && next.fetch.state === 'ok') {
			picked = openKey = '';
			ui.toast('The copy is in your list of backups. Restore it from there.');
			onfetched();
		}
		if (wasSending && !next.sync.running && copies) list();
		clearTimeout(timer);
		if (next.sync.running || next.fetch.running) timer = setTimeout(load, 2000);
	}

	function edit() {
		if (!st) return;
		form = { endpoint: st.endpoint, region: st.region, bucket: st.bucket, prefix: st.prefix, access_key: st.access_key ?? '', secret_key: '', keep: st.keep, recovery_key: '' };
		haveKey = false;
		error = '';
		editing = true;
	}

	async function run(what: string, fn: () => Promise<Status>) {
		busy = what;
		error = '';
		try {
			const r = await fn();
			if (r.recovery_key) {
				newKey = r.recovery_key;
				saved = false;
			}
			take(r);
			return true;
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
			return false;
		} finally {
			busy = '';
		}
	}

	async function save(e: SubmitEvent) {
		e.preventDefault();
		const body = { ...$state.snapshot(form), recovery_key: haveKey ? form.recovery_key : '' };
		if (await run('save', () => api.put<Status>('/backups/s3', body))) {
			editing = false;
			copies = null;
			form.secret_key = form.recovery_key = '';
			setTimeout(load, 1000);
		}
	}

	async function confirmKey() {
		if (await run('confirm', () => api.post<Status>('/backups/s3/key', { confirm: st?.pending }))) {
			newKey = '';
			setTimeout(load, 1000);
		}
	}

	async function renew() {
		if (st?.enabled && !(await ui.confirm({
			title: 'Make a new recovery key?',
			message: 'New copies are encrypted with the new key. Keep the old key too: copies already on S3 only open with it.',
			confirmLabel: 'Make a new key'
		}))) return;
		await run('key', () => api.post<Status>('/backups/s3/key'));
	}

	async function retry() {
		await run('sync', () => api.post<Status>('/backups/s3/sync'));
		setTimeout(load, 1000);
	}

	async function disconnect() {
		if (!(await ui.confirm({ title: 'Stop copying to S3?', message: 'Kern forgets the bucket and its keys. The copies already there stay, and still open with your recovery key.', confirmLabel: 'Stop copying', danger: true }))) return;
		await api.del('/backups/s3').catch((e) => ui.error(e));
		copies = null;
		newKey = '';
		editing = false;
		load();
	}

	async function list() {
		busy = 'list';
		error = '';
		try {
			copies = await api.get('/backups/s3/copies');
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		} finally {
			busy = '';
		}
	}

	const bringBack = (e: SubmitEvent) => {
		e.preventDefault();
		run('fetch', () => api.post<Status>('/backups/s3/copies', { name: picked, recovery_key: openKey }));
	};

	async function copyKey() {
		try {
			await navigator.clipboard.writeText(newKey);
			ui.toast('Recovery key copied');
		} catch {
			ui.toast('Could not copy. Select the key and copy it yourself.', { kind: 'error' });
		}
	}

	function downloadKey() {
		const url = URL.createObjectURL(new Blob([`# Recovery key for Kern backups (${st?.bucket}/${st?.prefix})\n# public key: ${st?.pending}\n${newKey}\n`], { type: 'text/plain' }));
		const a = document.createElement('a');
		a.href = url;
		a.download = 'kern-recovery-key.txt';
		a.click();
		setTimeout(() => URL.revokeObjectURL(url), 5000);
	}
</script>

{#if st}
	<div class="box">
		<div class="head">
			<div>
				<b>Encrypted copies on S3</b>
				<span>After each daily or manual backup, the newest one is encrypted here, then sent to a bucket on Amazon S3 or any service that works like it (Cloudflare R2, Backblaze B2, Hetzner, MinIO…). The provider can't read it.</span>
			</div>
			{#if !editing && !newKey}
				<div class="row">
					{#if !st.configured}
						<button class="btn primary" onclick={edit}><CloudUpload size={14} />Set up S3</button>
					{:else}
						<button class="btn" onclick={edit}>{st.has_secret ? 'Edit' : 'Finish setup'}</button>
						<button class="btn ghost" onclick={disconnect}>Stop copying</button>
					{/if}
				</div>
			{/if}
		</div>

		{#if newKey}
			<div class="key" role="group" aria-label="Recovery key">
				<b><KeyRound size={14} />Save your recovery key</b>
				<p>It is the only way to open these copies. Kern doesn't keep it, so nobody can recover it for you. Store it away from this server, for example in your password manager.</p>
				<code class="secret">{newKey}</code>
				<div class="row">
					<button class="btn" onclick={copyKey}><Copy size={14} />Copy</button>
					<button class="btn" onclick={downloadKey}><Download size={14} />Download</button>
				</div>
				<label class="check"><input type="checkbox" bind:checked={saved} />I have saved the recovery key somewhere safe</label>
				<div class="row"><button class="btn primary" disabled={!saved || !!busy} onclick={confirmKey}>Start copying</button></div>
			</div>
		{:else if editing}
			<form onsubmit={save}>
				<label><span>Server address</span><input class="input" bind:value={form.endpoint} placeholder="Leave empty for Amazon S3" autocomplete="off" spellcheck="false" /></label>
				<label><span>Region</span><input class="input" bind:value={form.region} placeholder="eu-central-1" autocomplete="off" spellcheck="false" autocapitalize="none" /></label>
				<label><span>Bucket</span><input class="input" bind:value={form.bucket} required autocomplete="off" spellcheck="false" autocapitalize="none" /></label>
				<label><span>Folder in the bucket</span><input class="input" bind:value={form.prefix} autocomplete="off" spellcheck="false" autocapitalize="none" /></label>
				<label><span>Access key ID</span><input class="input" bind:value={form.access_key} required autocomplete="off" spellcheck="false" autocapitalize="none" /></label>
				<label><span>Secret access key</span><input class="input" type="password" bind:value={form.secret_key} placeholder={st.has_secret ? 'Saved. Leave empty to keep it' : ''} autocomplete="new-password" /></label>
				<label><span>Daily copies to keep (0 keeps all)</span><input class="input" type="number" min="0" max="3650" bind:value={form.keep} /></label>
				{#if !st.enabled}
					<label class="check wide"><input type="checkbox" bind:checked={haveKey} />I already have a recovery key (from an earlier server)</label>
					{#if haveKey}<label class="wide"><span>Recovery key</span><input class="input mono" type="password" bind:value={form.recovery_key} placeholder="AGE-SECRET-KEY-1…" autocomplete="off" spellcheck="false" /></label>{/if}
				{/if}
				{#if error}<p class="bad wide" role="alert">{error}</p>{/if}
				<div class="row wide">
					<button class="btn primary" disabled={!!busy}>{busy === 'save' ? 'Checking the bucket…' : 'Check and save'}</button>
					<button type="button" class="btn ghost" disabled={!!busy} onclick={() => { editing = false; error = ''; }}>Cancel</button>
				</div>
			</form>
		{:else if st.configured}
			<div class="state">
				{#if !st.has_secret}
					<p class="warn"><TriangleAlert size={14} />Not copying. These settings came from a backup; finish the setup with your S3 keys and your recovery key.</p>
				{:else if st.needs_confirm}
					<p class="warn"><TriangleAlert size={14} />Not copying yet: the recovery key wasn't confirmed as saved.</p>
					<div class="row"><button class="btn" disabled={!!busy} onclick={renew}><KeyRound size={14} />Make a recovery key</button></div>
				{:else}
					<p>
						<code>{st.bucket}/{st.prefix}</code>
						{#if st.sync.running} · Encrypting and uploading…
						{:else if st.sync.ok_at} · Last copy {fullDate(st.sync.ok_at)}{st.sync.size ? ` (${fileSize(st.sync.size)})` : ''}
						{:else} · No copy yet. The next backup is sent there.{/if}
					</p>
					{#if st.sync.error && !st.sync.running}<p class="bad" role="alert"><TriangleAlert size={14} />The last upload failed. {st.sync.error} Kern tries again every hour.</p>{/if}
					{#if st.sync.warning}<p class="warn">{st.sync.warning}</p>{/if}
					{#if !auto}<p class="warn"><TriangleAlert size={14} />The automatic daily backup is off, so only backups you make yourself are sent.</p>{/if}
					<div class="row">
						{#if st.sync.error && !st.sync.running}<button class="btn" disabled={!!busy} onclick={retry}><RefreshCw size={14} />Try again now</button>{/if}
						<button class="btn" disabled={!!busy} onclick={list}><Download size={14} />{busy === 'list' ? 'Looking…' : copies ? 'Refresh the list' : 'Get a copy back…'}</button>
						<button class="btn ghost" disabled={!!busy} onclick={renew}><KeyRound size={14} />New recovery key</button>
					</div>
				{/if}
				{#if error}<p class="bad" role="alert">{error}</p>{/if}
				{#if st.fetch.error && !st.fetch.running}<p class="bad" role="alert">{st.fetch.name}: {st.fetch.error}</p>{/if}
			</div>
			{#if copies}
				<div class="copies">
					{#each copies as c (c.name)}
						<div class="copy">
							<div><b>{fullDate(c.created_at)}</b><span>{c.kind === 'auto' ? 'Automatic' : 'Manual'} · {fileSize(c.size)}</span></div>
							{#if picked !== c.name}
								<button class="btn ghost" disabled={st.fetch.running} onclick={() => { picked = c.name; openKey = ''; }}>Get back</button>
							{:else if st.fetch.running}
								<span>Downloading and decrypting…</span>
							{:else}
								<form class="row" onsubmit={bringBack}>
									<input class="input mono" type="password" aria-label="Recovery key" placeholder="Recovery key" bind:value={openKey} autocomplete="off" />
									<button class="btn primary" disabled={!openKey.trim() || !!busy}>Download</button>
									<button type="button" class="btn ghost" onclick={() => (picked = '')}>Cancel</button>
								</form>
							{/if}
						</div>
					{:else}<div class="copy"><span>No copies in this folder yet.</span></div>{/each}
				</div>
			{/if}
		{/if}
	</div>
{/if}

<style>
	.box { border: 1px solid var(--border); border-radius: var(--r-lg); background: var(--surface); margin: 12px 0; padding: 14px 16px; }
	.head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
	.head > div:first-child { flex: 1; min-width: 240px; }
	b { display: block; font-weight: 550; }
	.head span, .copy span, label > span { color: var(--text-3); font-size: 12.5px; }
	.row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
	form:not(.row) { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr)); gap: 12px; margin-top: 14px; }
	form:not(.row) label:not(.check) { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
	.wide { grid-column: 1 / -1; }
	.check { display: flex; align-items: center; gap: 8px; color: var(--text-2); }
	.check input { accent-color: var(--accent); }
	.mono { font-family: var(--font-mono); }
	.state { display: flex; flex-direction: column; gap: 10px; margin-top: 12px; }
	p { margin: 0; color: var(--text-2); font-size: 13px; overflow-wrap: anywhere; }
	p :global(svg) { vertical-align: -2px; margin-right: 6px; }
	.bad { color: var(--danger); }
	.key { display: flex; flex-direction: column; gap: 10px; margin-top: 14px; padding-top: 14px; border-top: 1px solid var(--border); }
	.key b { display: flex; align-items: center; gap: 6px; }
	code { font-family: var(--font-mono); font-size: 0.9em; background: var(--code-bg); padding: 0 4px; border-radius: var(--r-xs); }
	.secret { padding: 10px 12px; border-radius: var(--r-sm); font-size: 13px; overflow-wrap: anywhere; user-select: all; }
	.copies { margin-top: 12px; border-top: 1px solid var(--border); }
	.copy { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 0; border-bottom: 1px solid var(--border); flex-wrap: wrap; }
	.copy:last-child { border-bottom: 0; padding-bottom: 0; }
</style>

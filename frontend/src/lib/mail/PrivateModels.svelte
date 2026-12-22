<script>
  // @ts-nocheck: plain JavaScript, like MailSettings.
  // Settings → Mail → Private models (backend mail/private_ai.py, mail/model_prices.py): your own
  // OpenAI-compatible endpoints, which one does each job, what each costs, and where the money went.
  import { onMount } from 'svelte';
  import { CircleAlert, CircleCheck, Plus, RefreshCw } from '@lucide/svelte';
  import { ui } from '#lib/state/ui.svelte.ts';
  import { api } from './api.svelte.js';

  let priv = $state(null);
  let busy = $state('');
  let msg = $state(null);
  let tests = $state({}); // model id → result of the sample-email test
  let editing = $state(null); // null, 'new' or a model id
  // server: '' for a new server, else the id of a server already in the list (its address and key are used).
  const blankForm = { id: '', server: '', name: '', baseUrl: '', model: '', key: '', timeout: 300, maxTokens: 10000, priceMode: 'auto', priceIn: '', priceOut: '' };
  let form = $state({ ...blankForm });
  let guidance = $state('');
  let limitInput = $state('');

  onMount(load); // not awaited by anyone: an off PC takes a few seconds to say so

  function fill(d) {
    priv = d;
    guidance = d.guidance || '';
    limitInput = d.monthlyLimit != null ? String(d.monthlyLimit) : '';
  }
  async function load() {
    try {
      fill(await api.get('/private-ai'));
    } catch {
      /* leave the section out */
    }
  }
  async function post(body, what = 'save') {
    busy = what;
    msg = null;
    try {
      fill(await api.post('/private-ai', body));
      return true;
    } catch (e) {
      msg = { ok: false, text: e.message };
      return false;
    } finally {
      busy = '';
    }
  }

  // --- models -------------------------------------------------------------------------------

  function startAdd(server = '') {
    form = { ...blankForm, server };
    editing = 'new';
    msg = null;
  }
  function startEdit(m) {
    form = { id: m.id, name: m.label, baseUrl: m.baseUrl, model: m.model, key: '', timeout: m.timeout, maxTokens: m.maxTokens,
             priceMode: m.price.mode, priceIn: m.price.in ?? '', priceOut: m.price.out ?? '' };
    editing = m.id;
    msg = null;
  }
  async function saveModel() {
    const f = form;
    const price = { mode: f.priceMode, ...(f.priceMode === 'manual' ? { in: f.priceIn, out: f.priceOut } : {}) };
    const body = { name: f.name, model: f.model, timeout: f.timeout, maxTokens: f.maxTokens, price,
                   ...(f.server && !f.id ? { keyFrom: f.server } : { baseUrl: f.baseUrl }),
                   ...(f.id ? { id: f.id } : {}), ...(f.key ? { key: f.key } : {}) };
    if (await post({ saveModel: body }, 'model')) editing = null;
  }
  async function removeModel(m) {
    if (!confirm(`Remove ${m.name}? Its uses go to your first model, and its past spend stays in the history.`)) return;
    if (await post({ removeModel: m.id }, 'model') && editing === m.id) editing = null;
  }
  async function clearKey() {
    await post({ saveModel: { id: form.id, key: '' } }, 'model');
  }
  async function testModel(m) {
    busy = 'test:' + m.id;
    tests = { ...tests, [m.id]: null };
    try {
      const r = await api.post('/private-ai/test', { model: m.id });
      tests = { ...tests, [m.id]: r };
      if (r.settings) priv = { ...priv, activity: r.settings.activity, spending: r.settings.spending, budget: r.settings.budget };
    } catch (e) {
      tests = { ...tests, [m.id]: { ok: false, error: e.message } };
    } finally {
      busy = '';
    }
  }
  let editedModel = $derived(priv?.items?.find((m) => m.id === editing) ?? null);
  // The server the form is about: the edited model's, or the one picked for a new model.
  let formServer = $derived(priv?.servers?.find((s) => s.id === (editedModel ? editedModel.server : form.server)) ?? null);
  let offered = $derived(formServer?.offered ?? []);
  const host = (url) => { try { return new URL(url).host; } catch { return url; } };

  // --- uses -------------------------------------------------------------------------------------

  const ROLE_HINTS = {
    sorting: 'Inbox or Junk for new mail, its Inbox tab, and your feedback on a message.',
    chat: 'The Ask mail chat in the mail sidebar.',
    questions: 'The ✨ Intelligence popup on an open email (Summarize, Draft a reply, …).',
    recap: 'The email that lands in your Inbox every Monday morning.',
    intelligence: 'New chats in Intelligence. Any chat can still switch model from its menu.'
  };
  const OFF_LABEL = { questions: 'Same as Intelligence', intelligence: 'Workspace model (Settings → AI)' };
  const setRole = (role, id) => post({ roles: { [role]: id } }, 'roles');

  async function sendRecap() {
    try {
      await api.post('/private-ai/recap');
      ui.toast('Writing your recap. It lands in the Inbox when the model has read the week; see Recent activity if it never does.');
    } catch (e) {
      ui.toast(e.message);
    }
  }
  async function forgetLearned(line) {
    try {
      const r = await api.post('/private-ai', { forgetLearned: line });
      priv = { ...priv, learned: r.learned };
    } catch (e) {
      msg = { ok: false, text: e.message };
    }
  }

  // --- money ------------------------------------------------------------------------------------

  const money = (n) => '$' + Number(n).toFixed(2);
  const pct = (r) => Math.round((r || 0) * 100);
  const usd = (n) => (n == null ? '–' : n === 0 ? '$0' : n < 0.01 && n > 0 ? '<$0.01' : '$' + n.toFixed(n < 1 ? 3 : 2));
  const exact = (n) => (n == null ? '–' : n >= 0.01 || n === 0 ? usd(n) : '$' + Number(n.toPrecision(2))); // one call's cost
  const perM = (n) => (n == null ? '?' : n === 0 ? '$0' : '$' + (n < 0.1 ? Number(n.toPrecision(2)) : Number(n.toFixed(2))));
  const num = (n) => (n == null ? '–' : n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e4 ? Math.round(n / 1e3) + 'k' : n.toLocaleString());
  const resetDay = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString(undefined, { month: 'long', day: 'numeric' });
  const dayLabel = (iso) => new Date(iso + 'T12:00:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  const monthLabel = (ym) => new Date(ym + '-15T12:00:00').toLocaleDateString(undefined, { month: 'short', year: '2-digit' });

  /** The price line under a model, and where it came from. */
  function priceText(p) {
    const e = p.effective || {};
    const pair = `${perM(e.in)} in · ${perM(e.out)} out per 1M tokens`;
    const ref = e.ref ? ` Same model on OpenRouter (${e.ref}): ${perM(e.refIn)} in · ${perM(e.refOut)} out.` : '';
    switch (e.kind) {
      case 'manual': return { text: pair, src: 'Set by you' };
      case 'free': return { text: 'Free', src: 'Set by you' + ref };
      case 'local': return { text: 'Free', src: 'On your own machine or network.' + (ref || ' No hosted match found to compare with.') };
      case 'openrouter':
        if (e.perCall) return { text: 'Priced per call', src: e.perCall === 'preset'
          ? 'OpenRouter preset: its model is only known once it answers, so each call is priced from the cost OpenRouter reports for it'
          : 'OpenRouter picks the model per call and reports what each one cost' };
        return { text: e.in != null ? pair : 'Priced per call', src: 'OpenRouter: each call reports its exact cost' };
      case 'endpoint': return { text: pair, src: 'Listed by the server' };
      case 'catalog': return { text: '≈ ' + pair, src: `Estimate: OpenRouter's price for ${e.ref}. Set a price by hand if your provider charges differently.` };
      default: return { text: 'No price found', src: 'Set a price by hand to count what it costs.' };
    }
  }

  // The chart's use colours: fixed per use, validated for colour-blind separation on both surfaces.
  const USE_ORDER = ['sorting', 'chat', 'questions', 'recap', 'intelligence', 'test', 'other', 'earlier'];
  const USE_COLOR = { sorting: 1, chat: 3, questions: 5, recap: 2, intelligence: 4 };
  const useLabel = (k) => priv?.spending?.byUse?.find((p) => p.kind === k)?.label || { test: 'Tests', other: 'Other', questions: 'Questions about an email', intelligence: 'Intelligence', sorting: 'Sorting mail', chat: 'Ask mail', recap: 'Weekly recap' }[k] || k;
  const useVar = (k) => (USE_COLOR[k] ? `var(--pm-${USE_COLOR[k]})` : 'var(--pm-other)');

  let sp = $derived(priv?.spending);
  let dayMax = $derived(Math.max(0, ...(sp?.days ?? []).map((d) => d.cost)));
  let dayUses = $derived(USE_ORDER.filter((k) => (sp?.days ?? []).some((d) => d.kinds?.[k])));
  let monthMax = $derived(Math.max(0, ...(sp?.months ?? []).map((m) => m.cost)));
  let modelTotal = $derived((sp?.byModel ?? []).reduce((n, m) => n + m.cost, 0));
  let anySpend = $derived(!!sp && (sp.calls > 0 || sp.months.length > 0));
  let hoverDay = $state(null);
  let hoverMonth = $state(null);
  const H = 96; // chart height in px
  const segs = (d) => {
    let y = 0;
    const out = [];
    for (const k of USE_ORDER) {
      const v = d.kinds?.[k];
      if (!v || !dayMax) continue;
      const h = (v / dayMax) * H;
      out.push({ k, v, y, h });
      y += h;
    }
    return out;
  };
  const modelName = (id) => priv?.items?.find((m) => m.id === id)?.name || sp?.byModel?.find((m) => m.id === id)?.name || 'Removed model';

  const ACT = { recap: 'Weekly recap', recap_failed: 'Recap failed', junk: 'Junk', inbox: 'Inbox', unclear: 'No clear answer', offline: 'Offline', skipped: 'Skipped', feedback: 'Your feedback', saved: 'Saved a call', saving: 'Saving mode', limit: 'Limit reached' };
  function actTime(iso) {
    const d = new Date(iso);
    return d.toDateString() === new Date().toDateString() ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : d.toLocaleDateString([], { month: 'short', day: 'numeric' });
  }
</script>

{#if priv}
  <div class="section-title" id="private">Private models</div>
  <div class="group pm">
    <div class="item col">
      <div><b>Your own AI endpoints</b><span>OpenAI-compatible servers you choose: LM Studio, Ollama or llama.cpp on a PC, a hosted open-model API,
        or OpenRouter. Add as many as you like, then pick which one does each job below. Mail is only ever shown to these, never to
        Intelligence's hosted models (unless you send an email's questions there yourself). Plain http:// works. Kern runs on a server, so
        “localhost” means that server: use your PC's address on the network (in Docker, host.docker.internal reaches the machine it runs on).</span></div>
    </div>
    {#each priv.items as m (m.id)}
      {@const pt = priceText(m.price)}
      <div class="item col model" class:open={editing === m.id}>
        <div class="mhead">
          <div class="mname">
            <b>{m.name}</b>
            <span class="faint">{m.model || 'whichever model is loaded'} · {m.baseUrl}{m.shares ? ` · shares its key with ${m.shares} other${m.shares === 1 ? '' : 's'}` : ''}</span>
          </div>
          {#if m.online}<span class="test good" title="It answered just now"><CircleCheck size={13} /> Online</span>
          {:else if m.online === false}<span class="test bad" title={m.offlineReason || ''}><CircleAlert size={13} /> Offline</span>{/if}
        </div>
        <div class="mfacts">
          <span class="price" title={pt.src}><em>{pt.text}</em> <span class="faint">· {pt.src}</span></span>
          {#if m.roles.length}<span class="uses-chips">{#each m.roles as r (r)}<span class="chip">{priv.roleLabels[r]}</span>{/each}</span>{/if}
          <span class="faint">This month: {m.month.calls ? `${m.month.calls.toLocaleString()} call${m.month.calls === 1 ? '' : 's'}, ${m.month.estimated ? '≈ ' : ''}${usd(m.month.cost)}` : 'not used yet'}{m.month.value ? ` · saved ≈ ${usd(m.month.value)} vs. hosted` : ''}</span>
          {#if m.seen?.calls && (m.perCall || m.price.effective?.in == null)}<span class="faint">So far {m.seen.perM != null ? `≈ ${perM(m.seen.perM)} per 1M tokens` : ''}{m.seen.last ? ` · last call ${exact(m.seen.last.cost)} for ${num(m.seen.last.tokens)} tokens` : ''}</span>{/if}
          {#if m.seen?.routed}<span class="faint">Last answered by {m.seen.routed}</span>{/if}
          {#if m.account}<span class="faint">OpenRouter key: {usd(m.account.month)} this month{m.account.remaining != null ? `, ${usd(m.account.remaining)} left` : ''}</span>{/if}
        </div>
        <div class="row">
          <button class="btn ghost" disabled={!!busy} onclick={() => (editing === m.id ? (editing = null) : startEdit(m))}>{editing === m.id ? 'Close' : 'Edit'}</button>
          <button class="btn ghost" disabled={!!busy} onclick={() => testModel(m)} title="Sort a made-up promotional email with this model now">{busy === 'test:' + m.id ? 'Testing…' : 'Test'}</button>
          <button class="btn ghost" disabled={!!busy} onclick={() => removeModel(m)}>Remove</button>
          <button class="btn ghost" disabled={!!busy} onclick={() => startAdd(m.server)} title="Another model at this address, with the same key and its own price">
            <Plus size={13} /> Another model here</button>
        </div>
        {#if tests[m.id]}
          {@const t = tests[m.id]}
          <span class="test" class:good={t.ok && t.verdict === 'junk'} class:bad={!t.ok}>
            {#if t.ok}{#if t.verdict === 'junk'}<CircleCheck size={13} />{:else}<CircleAlert size={13} />{/if}
              {`Answered ${ACT[t.verdict] || t.verdict}` + (t.entry?.secs ? ` in ${t.entry.secs} s` : '') + (t.entry?.tokens ? ` (${t.entry.tokens.toLocaleString()} tokens${t.entry.cost != null ? ', ' + (t.entry.costEstimated ? '≈ ' : '') + usd(t.entry.cost) : ''})` : '') + `: ${t.reason}`}
            {:else}<CircleAlert size={13} /> {t.error}{/if}</span>
        {/if}
        {#if editing === m.id}{@render modelForm()}{/if}
      </div>
    {:else}
      <div class="item"><div><span>No private model yet. Add one: the first one does every job until you choose otherwise.</span></div></div>
    {/each}
    {#if editing === 'new'}
      <div class="item col model open"><b>Add a model</b>{@render modelForm()}</div>
    {:else}
      <div class="item">
        <div class="row">
          <button class="btn" disabled={!!busy} onclick={startAdd}><Plus size={14} /> Add a model</button>
          {#if priv.items.length}<button class="btn ghost" disabled={!!busy} onclick={() => post({ refreshPrices: true }, 'prices')} title="Look up every model's price again">
            <RefreshCw size={13} /> {busy === 'prices' ? 'Looking up prices…' : 'Refresh prices'}</button>{/if}
        </div>
      </div>
    {/if}
    {#if msg && !editing}<div class="item"><span class="test bad"><CircleAlert size={13} /> {msg.text}</span></div>{/if}
  </div>

  {#if priv.items.length}
    <div class="section-title">Uses</div>
    <div class="group">
      {#each Object.keys(priv.roleLabels) as r (r)}
        <div class="item">
          <div><b>{priv.roleLabels[r]}</b><span>{ROLE_HINTS[r]}</span></div>
          <div class="row">
            {#if r === 'sorting'}
              <label class="row faint toggle"><input type="checkbox" checked={priv.sortMail} onchange={(e) => post({ sortMail: e.currentTarget.checked })} /> On</label>
            {:else if r === 'recap'}
              <button class="btn ghost" onclick={sendRecap} title="Write this week's recap now">Send one now</button>
              <label class="row faint toggle"><input type="checkbox" checked={priv.weeklyRecap} onchange={(e) => post({ weeklyRecap: e.currentTarget.checked })} /> On</label>
            {/if}
            <select class="input rolesel" value={priv.roles[r]} disabled={busy === 'roles'} onchange={(e) => setRole(r, e.currentTarget.value)} aria-label={`Model for ${priv.roleLabels[r]}`}>
              {#if priv.optionalRoles.includes(r)}<option value="">{OFF_LABEL[r]}</option>{/if}
              {#each priv.items as m (m.id)}<option value={m.id}>{m.name}</option>{/each}
            </select>
          </div>
        </div>
      {/each}
      <div class="item col">
        <div><b>Your sorting rules</b><span>One rule per line, e.g. “Anything from pentel.com is junk.” or “Shop newsletters that arrive on a weekend are junk.”
          A line that names an address or domain is shown only with that sender's mail; a line that names none is shown with every email.
          The model also knows the current date and time and when each email arrived, so rules can be about the time of day, the weekday, or dates in the email (“Sales that have already ended are junk.”).</span></div>
        <textarea class="input" rows="4" maxlength="6000" bind:value={guidance} placeholder="Mail from myschool.edu is always inbox." aria-label="Your own sorting rules"></textarea>
        <div class="row"><button class="btn" disabled={!!busy || guidance === (priv.guidance || '')} onclick={() => post({ guidance })}>Save rules</button></div>
        {#if priv.learned?.length}
          <div class="learned">
            <span class="faint small-label">Learned from your feedback ({priv.learned.length})</span>
            <ul>
              {#each priv.learned as line (line)}
                <li><span>{line.replace(/^- /, '')}</span><button class="btn ghost" onclick={() => forgetLearned(line)}>Remove</button></li>
              {/each}
            </ul>
          </div>
        {/if}
      </div>
    </div>
  {/if}

  {#if anySpend || priv.items.length}
    {@const b = priv.budget}
    <div class="section-title">Spending</div>
    <div class="group">
      <div class="item col">
        <div><b>This month</b><span>Every call to a private model, from every use. Prices a provider reports are exact; the rest are worked out from
          tokens and the model's price, and marked ≈.</span></div>
        <div class="spends">
          <div class="spend"><em>{usd(sp.total)}</em><span>Spent{sp.estimated ? ` (≈ ${usd(sp.estimated)} estimated)` : ''}</span></div>
          {#if b?.priced}
            <div class="spend" title="This month so far, plus the daily average for the days left"><em>{usd(b.projected)}</em><span>By month’s end</span></div>
            <div class="spend" title="The daily average of the last 30 days × 365 ÷ 12"><em>≈ {usd(b.estMonth)}</em><span>Per month</span></div>
            <div class="spend" title="The daily average of the last 30 days × 365"><em>≈ {usd(b.estYear)}</em><span>Per year</span></div>
          {/if}
          <div class="spend"><em>{num(sp.calls)}</em><span>Calls · {num(sp.tokens)} tokens</span></div>
          {#if sp.value}<div class="spend good" title="Your local models' calls this month at the same model's OpenRouter price"><em>≈ {usd(sp.value)}</em><span>Saved by running locally</span></div>{/if}
        </div>
      </div>

      {#if sp.days.some((d) => d.calls)}
        <div class="item col">
          <div><b>Last 30 days</b><span>Spend per day, by use.{dayMax === 0 ? ' Everything was free.' : ''}</span></div>
          {#if dayUses.length > 1}
            <div class="legend">{#each dayUses as k (k)}<span><i style="background:{useVar(k)}"></i>{useLabel(k)}</span>{/each}</div>
          {/if}
          <div class="chart" role="group" aria-label="Spend per day over the last 30 days" onmouseleave={() => (hoverDay = null)}>
            <svg viewBox="0 0 {sp.days.length * 12} {H}" preserveAspectRatio="none" height={H}>
              {#each sp.days as d, i (d.day)}
                {#each segs(d) as s (s.k)}
                  <rect x={i * 12 + 2} y={H - s.y - s.h} width="8" height={Math.max(0, s.h - (s.y ? 1.5 : 0))} rx="2" fill={useVar(s.k)} />
                {/each}
                <rect class="hit" x={i * 12} y="0" width="12" height={H} onmouseenter={() => (hoverDay = i)} role="presentation" />
              {/each}
            </svg>
            <div class="axis faint"><span>{dayLabel(sp.days[0].day)}</span><span>{dayMax ? usd(dayMax) + ' max' : ''}</span><span>Today</span></div>
            {#if hoverDay != null}
              {@const d = sp.days[hoverDay]}
              <div class="tip" style="left:{((hoverDay + 0.5) / sp.days.length) * 100}%">
                <b>{dayLabel(d.day)}: {d.estimated ? '≈ ' : ''}{usd(d.cost)}</b>
                <span>{d.calls} call{d.calls === 1 ? '' : 's'} · {num(d.tokens)} tokens</span>
                {#each USE_ORDER.filter((k) => d.kinds?.[k]) as k (k)}<span><i style="background:{useVar(k)}"></i>{useLabel(k)}: {usd(d.kinds[k])}</span>{/each}
                {#each Object.entries(d.models || {}) as [id, v] (id)}<span class="faint">{modelName(id)}: {usd(v)}</span>{/each}
              </div>
            {/if}
          </div>
        </div>
      {/if}

      {#if sp.byModel.length}
        <div class="item col">
          <div><b>By model</b><span>This month. Per call is the average; ≈ marks spend worked out from tokens.</span></div>
          <div class="tablewrap">
            <table class="uses">
              <thead><tr><th>Model</th><th class="num">Calls</th><th class="num">In</th><th class="num">Out</th><th class="num">Spent</th><th class="num">Per call</th><th></th></tr></thead>
              <tbody>
                {#each sp.byModel as e (e.id)}
                  <tr title={Object.entries(e.kinds).filter(([, v]) => v).map(([k, v]) => `${useLabel(k)}: ${usd(v)}`).join('\n')}>
                    <td>{e.name}{#if e.removed} <span class="faint">(removed)</span>{/if}{#if e.value}<br /><span class="faint small-label">saved ≈ {usd(e.value)}</span>{/if}</td>
                    <td class="num">{e.calls.toLocaleString()}</td>
                    <td class="num">{num(e.prompt)}</td>
                    <td class="num">{num(e.completion)}</td>
                    <td class="num">{e.estimated && e.estimated >= e.cost - 1e-9 && e.cost ? '≈ ' : ''}{usd(e.cost)}</td>
                    <td class="num">{e.perCall != null ? usd(e.perCall) : '–'}</td>
                    <td class="share"><span class="bar" style="width:{modelTotal ? Math.round((e.cost / modelTotal) * 100) : 0}%"></span></td>
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
        </div>
      {/if}

      {#if sp.byUse.length}
        {@const total = sp.byUse.reduce((n, p) => n + (p.cost || 0), 0)}
        <div class="item col">
          <div><b>By use</b><span>This month.</span></div>
          <table class="uses">
            <thead><tr><th>Use</th><th class="num">Calls</th><th class="num">Tokens</th><th class="num">Spent</th><th></th></tr></thead>
            <tbody>
              {#each sp.byUse as p (p.kind)}
                <tr>
                  <td><i class="sw" style="background:{useVar(p.kind)}"></i>{p.label}</td>
                  <td class="num">{p.calls != null ? p.calls.toLocaleString() : '–'}</td>
                  <td class="num">{p.tokens != null ? num(p.tokens) : '–'}</td>
                  <td class="num">{usd(p.cost || 0)}</td>
                  <td class="share"><span class="bar" style="width:{total ? Math.round((p.cost / total) * 100) : 0}%"></span></td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}

      {#if sp.months.length > 1}
        <div class="item col">
          <div><b>By month</b><span>The last {sp.months.length} months. Hover a month for its models.</span></div>
          <div class="months" role="group" aria-label="Spend per month" onmouseleave={() => (hoverMonth = null)}>
            {#each sp.months as m, i (m.month)}
              <div class="mcol" role="presentation" onmouseenter={() => (hoverMonth = i)}>
                <span class="mval">{usd(m.cost)}</span>
                <span class="mbar" style="height:{monthMax ? Math.max(2, (m.cost / monthMax) * 72) : 2}px"></span>
                <span class="faint mlab">{monthLabel(m.month)}</span>
                {#if hoverMonth === i && Object.keys(m.models).length}
                  <div class="tip up">{#each Object.entries(m.models) as [id, v] (id)}<span>{modelName(id)}: {usd(v)}</span>{/each}</div>
                {/if}
              </div>
            {/each}
          </div>
        </div>
      {/if}
    </div>

    {#if b}
      <div class="group">
        <div class="item col budget">
          <div><b>Monthly limit</b><span>The most Kern may spend on all private models together in a calendar month, estimates included. Up to {pct(b.saveAt)}% of it
            nothing changes. From there the built-in filter sorts a growing share of new mail instead of the model: almost none at {pct(b.saveAt)}%,
            about half halfway to the limit, nearly all just before it (never mail that looks risky, nor a sender you have a rule about). At the limit
            Kern stops using private models until the 1st: the built-in filter sorts everything, and Ask mail, the weekly recap and Intelligence chats on a private model pause.</span></div>
          {#if !b.priced}<span class="faint small">Nothing has cost money yet (local models are free), so a limit can't be reached.</span>{/if}
          <div class="row lim">
            <span class="faint">$</span><input class="input port" style="width:90px" type="number" min="0.01" step="0.01" bind:value={limitInput} placeholder="No limit" aria-label="Monthly limit in dollars" />
            <span class="faint">a month</span>
            <button class="btn" disabled={!!busy || String(limitInput ?? '') === String(priv.monthlyLimit ?? '')} onclick={() => post({ monthlyLimit: limitInput === '' || limitInput == null ? null : limitInput })}>Save limit</button>
            {#if priv.monthlyLimit != null}<button class="btn ghost" disabled={!!busy} onclick={() => post({ monthlyLimit: null })}>No limit</button>{/if}
          </div>
          {#if b.limit}
            <div class="meter" class:warn={b.level === 'saving'} class:over={b.level === 'stopped'} role="meter" aria-valuemin="0" aria-valuemax={b.limit} aria-valuenow={b.month} aria-label="Spent this month">
              <i style="width:{Math.min(100, pct(b.ratio))}%"></i><s style="left:{pct(b.saveAt)}%" title="Saving starts here"></s>
            </div>
            <span class="small budget-state {b.level}">
              {#if b.level === 'stopped'}<CircleAlert size={13} /> Limit reached: {usd(b.month)} of {money(b.limit)}. Kern isn't using private models until {resetDay(b.resets)}; raise the limit to turn them back on now.
              {:else if b.level === 'saving'}<CircleAlert size={13} /> Saving: {usd(b.month)} of {money(b.limit)} used ({pct(b.ratio)}%). The built-in filter now sorts about {Math.round((b.pressure || 0) * 100)}% of new mail instead of the model.
              {:else}{usd(b.month)} of {money(b.limit)} used this month ({pct(b.ratio)}%). Saving starts at {money(b.limit * b.saveAt)}.{#if b.projected > b.limit}{' '}At this pace it reaches the limit before the month ends.{/if}{/if}
            </span>
          {/if}
        </div>
        <details class="item col act">
          <summary><b>Recent activity</b><span>{priv.activity?.length ? `The last ${priv.activity.length === 1 ? 'thing' : priv.activity.length + ' things'} the private models did.` : 'Nothing yet. New mail shows up here as it arrives.'}</span></summary>
          {#if priv.activity?.length}
            <ul class="list actlist">
              {#each priv.activity as a, i (a.at + i)}
                <li>
                  <span class="faint when">{actTime(a.at)}</span>
                  <span class="ev ev-{a.event}">{ACT[a.event] || a.event}</span>
                  <span class="what"><b class="inline">{a.test ? 'Test: ' : ''}{a.subject || '(no subject)'}</b> <span class="faint">{a.from}</span>
                    {#if a.reason || a.error}<br /><span class="faint">{a.reason || a.error}</span>{/if}
                    {#if a.secs != null}<br /><span class="faint small">{[a.by || '', `${a.secs} s`, a.tokens ? `${a.tokens.toLocaleString()} tokens` + (a.thinking ? ` (${a.thinking.toLocaleString()} thinking)` : '') : '', a.cost != null ? (a.costEstimated ? '≈ ' : '') + usd(a.cost) : '', a.finish && a.finish !== 'stop' ? `stopped: ${a.finish}` : '', a.model || ''].filter(Boolean).join(' · ')}</span>{/if}</span>
                </li>
              {/each}
            </ul>
            <button class="btn ghost small" onclick={load}>Refresh</button>
          {/if}
        </details>
      </div>
    {/if}
  {/if}
{/if}

{#snippet modelForm()}
  {@const shared = editing === 'new' && !!form.server}
  <div class="mform">
    {#if editing === 'new' && priv.servers?.length}
      <div class="row lim">
        <span class="faint">Server</span>
        <select class="input wide" bind:value={form.server} aria-label="Server">
          <option value="">A new server…</option>
          {#each priv.servers as sv (sv.id)}
            <option value={sv.id}>{host(sv.baseUrl)}{sv.hasKey ? ' (key saved)' : ''} · {sv.models.length} model{sv.models.length === 1 ? '' : 's'}</option>
          {/each}
        </select>
      </div>
    {/if}
    <div class="row">
      <input class="input" style="width:180px" bind:value={form.name} placeholder={shared ? 'Name, e.g. Smart' : 'Name, e.g. Desk PC'} aria-label="Name" maxlength="80" />
      {#if shared}
        <span class="faint">Uses {formServer?.baseUrl}{formServer?.hasKey ? ' and its saved key' : ''}.</span>
      {:else}
        <input class="input wide" bind:value={form.baseUrl} placeholder="http://192.168.1.20:1234/v1" aria-label="Address" />
      {/if}
    </div>
    <div class="row">
      <input class="input wide" bind:value={form.model} list="pm-offered"
             placeholder={formServer?.provider === 'openrouter' ? 'Model or preset, e.g. qwen/qwen3.8-27b or @preset/mail' : 'Model (empty: whichever is loaded)'} aria-label="Model name" />
      {#if !shared}
        <input class="input" type="password" bind:value={form.key} autocomplete="off" style="width:170px"
               placeholder={editedModel?.hasKey ? 'Key saved' : 'API key (optional)'} aria-label="API key" />
        {#if editedModel?.hasKey}<button class="btn ghost" disabled={!!busy} onclick={clearKey}>Remove key</button>{/if}
      {/if}
    </div>
    {#if editedModel?.shares && !shared}<p class="hint">A new key here goes to the {editedModel.shares} other model{editedModel.shares === 1 ? '' : 's'} on this server too.</p>{/if}
    <datalist id="pm-offered">{#each offered as o (o)}<option value={o}></option>{/each}</datalist>
    <div class="row lim"><span class="faint">Wait up to</span><input class="input port" type="number" min="10" max="900" bind:value={form.timeout} aria-label="Seconds to wait for an answer" /><span class="faint">seconds; write up to</span>
      <input class="input port" style="width:90px" type="number" min="200" max="200000" bind:value={form.maxTokens} aria-label="Most tokens it may write" /><span class="faint">tokens per answer (thinking models use thousands)</span></div>
    <div class="row lim">
      <span class="faint">Price</span>
      <div class="seg" role="radiogroup" aria-label="Price">
        {#each [['auto', 'Look it up'], ['manual', 'Set by hand'], ['free', 'Free']] as [k, l] (k)}
          <button type="button" role="radio" aria-checked={form.priceMode === k} class:on={form.priceMode === k} onclick={() => (form.priceMode = k)}>{l}</button>
        {/each}
      </div>
      {#if form.priceMode === 'manual'}
        <span class="faint">$</span><input class="input port" type="number" min="0" step="0.01" bind:value={form.priceIn} aria-label="Dollars per million input tokens" />
        <span class="faint">in, $</span><input class="input port" type="number" min="0" step="0.01" bind:value={form.priceOut} aria-label="Dollars per million output tokens" />
        <span class="faint">out per million tokens</span>
      {/if}
    </div>
    {#if form.priceMode === 'auto'}<p class="hint">Kern looks the price up when you save: OpenRouter's own price, a price the server lists, free for a server on your network (with what the same model costs on OpenRouter, to compare), or OpenRouter's price for the same model as an estimate. An OpenRouter preset (@preset/name) has no price until it answers, so each of its calls is priced from the cost OpenRouter reports.</p>{/if}
    <div class="row">
      <button class="btn primary" disabled={!!busy || !(shared || form.baseUrl.trim())} onclick={saveModel}>{busy === 'model' ? 'Checking…' : editing === 'new' ? 'Add model' : 'Save'}</button>
      <button class="btn ghost" disabled={!!busy} onclick={() => { editing = null; msg = null; }}>Cancel</button>
    </div>
    {#if msg}<span class="test bad"><CircleAlert size={13} /> {msg.text}</span>{/if}
  </div>
{/snippet}

<style>
  .pm, .group { --pm-1: var(--c-blue); --pm-2: var(--c-yellow); --pm-3: var(--c-purple); --pm-4: var(--c-orange); --pm-5: var(--c-pink); --pm-other: var(--c-gray); }
  .group { border: 1px solid var(--border); border-radius: var(--r-sm); margin-bottom: 8px; }
  .item { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 10px 14px; border-top: 1px solid var(--border); flex-wrap: wrap; }
  .item.col { flex-direction: column; align-items: stretch; flex-wrap: nowrap; gap: 8px; }
  .item:first-child { border-top: 0; }
  .item > div:first-child { flex: 1; min-width: 220px; }
  .item b { display: block; font-weight: 550; }
  .item span { color: var(--text-3); font-size: 12.5px; }
  .row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .wide { width: min(280px, 100%); }
  .port { width: 76px; }
  .hint { margin: 0; font-size: 12.5px; color: var(--text-2); }
  .small { font-size: 12px; }
  .small-label { font-size: 12px; }
  .inline { display: inline !important; }
  textarea.input { width: 100%; font-family: var(--font-sans); }
  .test { display: inline-flex !important; align-items: center; gap: 5px; }
  .test.good { color: var(--c-green) !important; }
  .test.bad { color: var(--danger) !important; }
  .seg { display: flex; padding: 2px; border-radius: var(--r-lg); background: var(--surface-2); flex-wrap: wrap; }
  .seg button { padding: 3px 11px; border-radius: var(--r-xs); color: var(--text-2); border: 0; background: none; }
  .seg button.on { background: var(--surface); color: var(--text); box-shadow: 0 0 0 1px var(--border-strong); }

  .model.open { background: color-mix(in srgb, var(--accent) 4%, transparent); }
  .mhead { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
  .mname { display: flex; flex-direction: column; min-width: 0; }
  .mname .faint { overflow-wrap: anywhere; }
  .mfacts { display: flex; flex-direction: column; gap: 3px; }
  .price em { font-style: normal; color: var(--text); font-weight: 550; font-variant-numeric: tabular-nums; }
  .uses-chips { display: flex; flex-wrap: wrap; gap: 4px; }
  .mform { display: grid; gap: 8px; padding-top: 4px; }
  .rolesel { width: 210px; height: 30px; }
  .toggle { align-items: center; gap: 4px; font-size: 12.5px; }

  .spends { display: flex; flex-wrap: wrap; gap: 8px; }
  .spend { min-width: 92px; padding: 8px 12px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface-2, var(--bg-side)); }
  .spend em { display: block; font-style: normal; font-size: 17px; font-weight: 650; font-variant-numeric: tabular-nums; color: var(--text); }
  .spend span { font-size: 11.5px; }
  .spend.good em { color: var(--c-green); }

  .legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 12px; }
  .legend span, .tip span { display: inline-flex; align-items: center; gap: 5px; color: var(--text-2); }
  .legend i, .tip i, .sw { display: inline-block; width: 9px; height: 9px; border-radius: var(--r-xs); flex: none; }
  .sw { margin-right: 6px; vertical-align: -1px; }
  .chart { position: relative; width: 100%; max-width: 620px; }
  .chart svg { display: block; width: 100%; }
  .chart .hit { fill: transparent; cursor: default; }
  .chart .hit:hover { fill: var(--hover); }
  .axis { display: flex; justify-content: space-between; font-size: 11px; margin-top: 3px; border-top: 1px solid var(--border); padding-top: 3px; }
  .tip { position: absolute; bottom: calc(100% - 4px); transform: translateX(-50%); z-index: 5; display: flex; flex-direction: column; gap: 2px; min-width: 150px;
         padding: 7px 9px; border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface); box-shadow: var(--shadow); font-size: 12px; pointer-events: none; white-space: nowrap; }
  .tip b { color: var(--text); font-weight: 600; }
  .tip.up { bottom: 100%; left: 50%; }

  .tablewrap { overflow-x: auto; }
  .uses { width: 100%; max-width: 620px; border-collapse: collapse; font-size: 12.5px; }
  .uses th { text-align: left; font-weight: 550; color: var(--text-3); padding: 4px 8px 4px 0; border-bottom: 1px solid var(--border); }
  .uses td { padding: 5px 8px 5px 0; border-bottom: 1px solid var(--border); color: var(--text-2); }
  .uses tr:last-child td { border-bottom: 0; }
  .uses .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .uses .share { width: 22%; }
  .uses .bar { display: block; height: 6px; min-width: 2px; border-radius: var(--r-xs); background: var(--accent); opacity: .75; }

  .months { display: flex; align-items: flex-end; gap: 6px; height: 118px; max-width: 620px; }
  .mcol { position: relative; flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 3px; min-width: 0; height: 100%; }
  .mcol:hover .mbar { opacity: 1; }
  .mbar { display: block; width: 70%; max-width: 28px; border-radius: var(--r-sm) var(--r-sm) 0 0; background: var(--pm-1); opacity: .85; }
  .mval { font-size: 10.5px; color: var(--text-2) !important; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .mlab { font-size: 10.5px; white-space: nowrap; }

  .meter { position: relative; height: 8px; border-radius: var(--r-xs); background: var(--bg-sunken); overflow: hidden; }
  .meter i { position: absolute; inset: 0 auto 0 0; border-radius: var(--r-xs); background: var(--c-green); }
  .meter.warn i { background: var(--c-orange); }
  .meter.over i { background: var(--danger); }
  .meter s { position: absolute; top: 0; bottom: 0; width: 2px; margin-left: -1px; background: var(--text-3); opacity: .6; }
  .budget-state { display: flex !important; align-items: center; gap: 6px; }
  .budget-state.saving { color: var(--c-orange) !important; }
  .budget-state.stopped { color: var(--danger) !important; }

  .learned { display: flex; flex-direction: column; gap: 6px; }
  .learned ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
  .learned li { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; font-size: 12.5px; color: var(--text-2); line-height: 1.45; padding: 6px 8px; border: 1px solid var(--border); border-radius: var(--radius-sm); }
  .learned li span { min-width: 0; overflow-wrap: anywhere; }
  .learned li .btn { flex: none; font-size: 12px; padding: 0 8px; height: 26px; }

  .act summary { cursor: pointer; display: grid; gap: 2px; }
  .list { list-style: none; margin: 0; padding: 0; display: grid; gap: 2px; }
  .actlist { margin-top: 8px; gap: 8px; }
  .actlist li { display: flex; justify-content: flex-start; align-items: flex-start; gap: 10px; }
  .actlist .when { flex: none; width: 64px; font-size: 12px; }
  .actlist .what { flex: 1; min-width: 0; font-size: 13px; overflow-wrap: anywhere; text-align: left; }
  .act b.inline { display: inline; }
  .act .ev { flex: none; font-size: 11.5px; padding: 1px 7px; border-radius: var(--r-sm); background: var(--bg-sunken); color: var(--text-2); }
  .act .ev-junk { color: var(--danger); }
  .act .ev-inbox { color: var(--c-green); }
  .act .ev-offline, .act .ev-unclear, .act .ev-saving, .act .ev-saved { color: var(--c-amber, var(--text-2)); }
  .act .ev-limit { color: var(--danger); }
</style>

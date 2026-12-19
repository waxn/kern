<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // Ask about your mail: a chat with the mail assistant (backend/mail/ai_chat.py), laid out like
  // Intelligence (src/routes/intelligence). Chats are saved on your server (MailChat) and only your
  // private model reads them.
  import { onMount, tick } from 'svelte';
  import { ArrowUp, MessageSquarePlus, PanelLeft, Trash2 } from '@lucide/svelte';
  import { api, gate } from '../api.svelte.js';
  import { navLink } from '../router.svelte.js';
  import { renderMarkdown } from '#lib/ai/md.ts';
  import Sparkle from '#lib/ai/Sparkle.svelte';
  import { ui } from '#lib/state/ui.svelte.ts';
  import { streamPost } from '#lib/stream.ts';
  import { ai } from '#lib/ai/ai.svelte.ts';

  const IDEAS = [
    'What is waiting for my reply?',
    'Summarize what came in this week',
    'What do I have on my calendar and task list today?',
    'Any bills or receipts I should look at?',
  ];
  const KEY = 'kern.askmail.chat';
  const narrow = () => typeof window !== 'undefined' && window.matchMedia('(max-width: 720px)').matches;

  let chats = $state([]);
  let chat = $state(null); // {id, title, updated_at, messages}
  let input = $state('');
  let busy = $state(false);
  let pendingText = $state('');
  // While an answer streams in: the searches and reads so far, and the text being written.
  let liveSteps = $state([]);
  let liveText = $state('');
  let error = $state('');
  let listOpen = $state(!narrow());
  let scroller = $state(null);
  let box = $state(null);

  const messages = $derived(chat?.messages ?? []);

  // Which private model answers: '' for the one chosen for Ask mail in Settings, else a model's id. A saved
  // chat keeps the model that last answered in it.
  let picked = $state('');
  const privModels = $derived((ai.config?.models ?? []).filter((m) => m.private));
  const defaultModel = $derived(privModels.find((m) => m.askMail) ?? privModels[0] ?? null);
  // A model removed in Settings since it was picked: back to the default.
  $effect(() => {
    if (picked && ai.config && !privModels.some((m) => m.private_id === picked)) picked = '';
  });
  function pickFor(c) {
    const last = [...(c?.messages ?? [])].reverse().find((m) => m.role === 'assistant' && m.modelId);
    picked = last && last.modelId !== defaultModel?.private_id && privModels.some((m) => m.private_id === last.modelId) ? last.modelId : '';
  }

  function failure(e) {
    if (e?.status === 409) return 'The assistant is busy with another request. Try again in a moment.';
    return (e && e.message) || 'Something went wrong. Try again.';
  }

  async function loadList() {
    try {
      chats = await api.get('/ai/chats');
    } catch {
      /* the list just stays as it was */
    }
  }
  async function openChat(id) {
    if (busy) return;
    error = '';
    try {
      chat = await api.get(`/ai/chats/${id}`);
      pickFor(chat);
      sessionStorage.setItem(KEY, String(id));
      if (narrow()) listOpen = false;
      await tick();
      scroll(false);
    } catch {
      chat = null;
      sessionStorage.removeItem(KEY);
      loadList();
    }
  }
  function newChat() {
    if (busy) return;
    chat = null;
    error = '';
    input = '';
    picked = '';
    sessionStorage.removeItem(KEY);
    if (narrow()) listOpen = false;
    tick().then(() => { grow(); box?.focus(); });
  }
  async function remove(c, e) {
    e.stopPropagation();
    const ok = await ui.confirm({
      title: `Delete “${c.title}”?`, message: 'The conversation is removed from your server.',
      confirmLabel: 'Delete chat', danger: true,
    });
    if (!ok) return;
    await api.del(`/ai/chats/${c.id}`).catch((err) => ui.error(err));
    if (chat?.id === c.id) newChat();
    loadList();
  }

  onMount(() => {
    loadList();
    ai.load(true).then(() => chat && pickFor(chat)); // the private models, as Settings has them now
    const last = sessionStorage.getItem(KEY);
    if (last) openChat(last);
    box?.focus();
  });

  async function send(text = input) {
    text = text.trim();
    if (!text || busy) return;
    busy = true;
    error = '';
    pendingText = text;
    input = '';
    grow();
    await tick();
    scroll();
    try {
      const done = await streamPost('/api/mail/ai/chat/stream', { chat: chat?.id ?? null, text, ...(picked ? { model: picked } : {}) }, onEvent);
      const { type: _t, ...res } = done;
      if (res.chat) {
        chat = res.chat;
        sessionStorage.setItem(KEY, String(res.chat.id));
      } else {
        // Deleted in another tab while the model worked: show the answer, unsaved.
        chat = { id: null, title: text, messages: [...messages, { role: 'user', content: text }, { role: 'assistant', content: res.reply, ...res }] };
      }
      loadList();
    } catch (e) {
      if (e?.status === 404) chat = null;
      if (e?.status === 403 && String(e.data?.code || '').startsWith('needs_2fa')) {
        gate.code = e.data.code;
        gate.detail = e.data.detail;
      }
      if (!input.trim()) input = text;
      error = failure(e);
      await tick();
      grow();
    } finally {
      busy = false;
      pendingText = '';
      liveSteps = [];
      liveText = '';
      await tick();
      scroll();
      box?.focus();
    }
  }

  function onEvent(ev) {
    const follow = !scroller || scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
    if (ev.type === 'live') liveText = ev.text;
    else if (ev.type === 'step') liveSteps = [...liveSteps, ev.step];
    else return;
    if (follow) tick().then(() => scroll(false));
  }

  function scroll(smooth = true) {
    if (scroller) scroller.scrollTo({ top: scroller.scrollHeight, behavior: smooth ? 'smooth' : 'auto' });
  }
  // The box is as tall as what is typed in it, up to a limit.
  function grow() {
    if (!box) return;
    box.style.height = 'auto';
    box.style.height = Math.min(box.scrollHeight, 220) + 'px';
  }
  function onKey(e) {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send();
    }
  }

  const hasThought = (m) => !!(m.thinking || m.steps?.length);
  function thoughtTitle(m) {
    const n = m.steps?.length || 0;
    const secs = m.seconds >= 1 ? `Thought for ${Math.round(m.seconds)}s` : 'Thinking';
    return n ? `${secs} · ${n} step${n === 1 ? '' : 's'}` : secs;
  }
  function when(iso) {
    const d = new Date(iso);
    return d.toDateString() === new Date().toDateString()
      ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
      : d.toLocaleDateString([], { month: 'short', day: 'numeric' });
  }
  function stamp(iso) {
    const d = new Date(iso);
    const time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    return d.toDateString() === new Date().toDateString() ? time : `${d.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${time}`;
  }
  function price(c) {
    if (c === 0) return '$0';
    return c < 0.01 ? '$' + Number(c.toPrecision(2)) : '$' + c.toFixed(c < 1 ? 3 : 2);
  }
  // Under a reply: when it came, how long it took, how fast the model wrote, and what it cost.
  function meta(m) {
    const out = [];
    if (m.at) out.push({ text: stamp(m.at), title: new Date(m.at).toLocaleString() });
    if (m.seconds != null) out.push({ text: `${m.seconds < 10 ? m.seconds.toFixed(1) : Math.round(m.seconds)} s`, title: 'Time to answer, searches included' });
    if (m.tps) out.push({ text: `${m.tps >= 100 ? Math.round(m.tps) : m.tps} tok/s`, title: `${m.tokens} tokens written` });
    if (m.local && !m.cost) out.push({ text: 'Free', title: 'Answered on a machine you run' });
    else if (m.cost != null) out.push({ text: (m.costEstimated ? '≈ ' : '') + price(m.cost), title: m.costEstimated ? "Worked out from the model's price per token" : 'What the provider charged for this answer' });
    return out;
  }
</script>

<div class="askmail">
  {#if listOpen}
    <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
    <div class="scrim" onclick={() => (listOpen = false)}></div>
    <aside class="chats">
      <div class="chats-head">
        <span class="faint">Chats</span>
        <button class="icon-btn" title="New chat" onclick={newChat} disabled={busy}><MessageSquarePlus size={15} /></button>
      </div>
      <div class="chat-list">
        {#each chats as c (c.id)}
          <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
          <div class="chat-row" class:active={chat?.id === c.id} onclick={() => openChat(c.id)}>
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
      <span class="title truncate">{chat?.title || 'Ask mail'}</span>
      {#if chat}
        <button class="btn ghost" onclick={newChat} disabled={busy}><MessageSquarePlus size={14} />New chat</button>
      {/if}
    </header>

    <div class="scroll" bind:this={scroller} aria-live="polite">
      {#if !messages.length && !busy}
        <div class="hello">
          <div class="mark"><Sparkle size={44} /></div>
          <h1>Ask mail</h1>
          <p class="muted">Search your mail, read conversations, and check your calendar and tasks. Answers come from your own
            private model, and chats are kept on your server.</p>
          <div class="ideas">
            {#each IDEAS as idea (idea)}
              <button class="idea" onclick={() => send(idea)}>{idea}</button>
            {/each}
          </div>
        </div>
      {:else}
        <div class="thread">
          {#each messages as m, i (i)}
            {#if m.role === 'user'}
              <div class="msg user"><div class="bubble">{m.content}</div></div>
            {:else}
              <div class="msg bot">
                <span class="avatar"><Sparkle size={15} /></span>
                <div class="reply">
                  {#if hasThought(m)}
                    <details class="think">
                      <summary><span class="chev" aria-hidden="true"></span>{thoughtTitle(m)}</summary>
                      <div class="thought">
                        {#if m.steps?.length}
                          <ol class="steps">
                            {#each m.steps as s, j (j)}
                              <li><b>{s.label}</b>{#if s.detail}<span> · {s.detail}</span>{/if}</li>
                            {/each}
                          </ol>
                        {/if}
                        {#if m.thinking}<p class="reasoning">{m.thinking}</p>{/if}
                      </div>
                    </details>
                  {/if}
                  <div class="prose">{@html renderMarkdown(m.content)}</div>
                  {#if m.sources?.length}
                    <div class="sources" aria-label="Sources">
                      {#each m.sources as s (s.thread_id)}
                        <a class="src" href={`/mail/all/t/${s.thread_id}`} use:navLink title={s.subject || '(no subject)'}>{s.subject || '(no subject)'}</a>
                      {/each}
                    </div>
                  {/if}
                  <div class="meta">
                    <span class="model" class:local={m.local} title={m.local ? 'Answered on a machine you run' : 'Answered by a hosted model'}>{m.model || (m.local ? 'Local model' : 'Hosted model')}</span>
                    {#each meta(m) as x (x.text)}<span class="dot" aria-hidden="true">·</span><span title={x.title}>{x.text}</span>{/each}
                  </div>
                </div>
              </div>
            {/if}
          {/each}
          {#if busy}
            <div class="msg user"><div class="bubble">{pendingText}</div></div>
            <div class="msg bot">
              <span class="avatar busy"><Sparkle size={15} /></span>
              <div class="reply">
                {#if liveSteps.length}
                  <ol class="steps live-steps">
                    {#each liveSteps as s, j (j)}<li><b>{s.label}</b>{#if s.detail}<span> · {s.detail}</span>{/if}</li>{/each}
                  </ol>
                {/if}
                {#if liveText}
                  <div class="prose">{@html renderMarkdown(liveText)}</div>
                {:else}
                  <span class="working">{liveSteps.length ? 'Reading and thinking…' : 'Searching your mail and thinking…'}</span>
                {/if}
              </div>
            </div>
          {/if}
        </div>
      {/if}
    </div>

    <div class="composer-wrap">
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <form class="composer" onsubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea bind:this={box} rows="1" bind:value={input} oninput={grow} onkeydown={onKey}
                  placeholder={chat ? 'Reply…' : 'Ask about your mail, calendar or tasks…'} aria-label="Question"></textarea>
        <div class="comp-foot">
          {#if privModels.length > 1}
            <select class="pick" bind:value={picked} disabled={busy} aria-label="Model" title="Which private model answers. Settings → Mail picks the default.">
              <option value="">{defaultModel ? defaultModel.name : 'Default model'}{defaultModel ? ' (default)' : ''}</option>
              {#each privModels.filter((m) => m.private_id !== defaultModel?.private_id) as m (m.private_id)}
                <option value={m.private_id}>{m.name}</option>
              {/each}
            </select>
          {:else}
            <span class="hint faint">{defaultModel?.name || 'Private model'}</span>
          {/if}
          <span class="grow"></span>
          <button class="send" type="submit" disabled={busy || !input.trim()} aria-label="Send" title="Send (Enter)">
            <ArrowUp size={16} strokeWidth={2.25} />
          </button>
        </div>
      </form>
      <p class="note faint">Enter to send · Shift+Enter for a new line</p>
    </div>
  </section>
</div>

<style>
  .askmail { position: relative; display: flex; flex: 1; width: 100%; height: 100%; min-height: 0; font-size: 14px; }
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
  .scrim { display: none; }

  .main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  .bar { display: flex; align-items: center; gap: 8px; height: 40px; flex: none; padding: 0 12px 0 8px; border-bottom: 1px solid var(--border); }
  .bar .title { flex: 1; font-weight: 550; }
  .scroll { flex: 1; min-height: 0; overflow-y: auto; }

  .hello { max-width: 620px; margin: 0 auto; padding: 12vh 24px 24px; text-align: center; }
  .mark { display: inline-grid; place-items: center; width: 76px; height: 76px; border-radius: 22px; margin-bottom: 14px;
    background: radial-gradient(circle at 50% 40%, color-mix(in srgb, var(--accent) 22%, transparent), transparent 70%); }
  .mark :global(.sparkle) { animation: breathe 4s var(--ease) infinite; }
  @keyframes breathe { 50% { transform: rotate(45deg) scale(1.06); } }
  .hello h1 { font-size: 28px; font-weight: 650; letter-spacing: -0.02em; margin: 0 0 6px; }
  .hello p { margin: 0 auto 24px; max-width: 480px; line-height: 1.55; }
  .ideas { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; text-align: left; }
  .idea { padding: 10px 12px; border: 1px solid var(--border-strong); border-radius: var(--r-md); background: var(--surface); color: var(--text-2); line-height: 1.4; font-size: 13.5px; text-align: left;
    transition: border-color .15s var(--ease), color .15s var(--ease), background .15s var(--ease); }
  .idea:hover { color: var(--text); border-color: color-mix(in srgb, var(--accent) 45%, var(--border-strong)); background: color-mix(in srgb, var(--accent) 6%, var(--surface)); }

  .thread { max-width: 760px; margin: 0 auto; padding: 24px 24px 12px; display: flex; flex-direction: column; gap: 18px; }
  .msg.user { display: flex; justify-content: flex-end; }
  .bubble { max-width: 85%; padding: 8px 13px; border-radius: 14px 14px 4px 14px; background: var(--surface-2); white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.5; }
  .msg.bot { display: flex; gap: 12px; align-items: flex-start; }
  .avatar { flex: none; display: grid; place-items: center; width: 28px; height: 28px; border-radius: var(--r-sm); border: 1px solid var(--border-strong); background: var(--surface); }
  .avatar.busy :global(.sparkle) { animation: star-breathe 1.6s ease-in-out infinite; transform-origin: center; }
  @keyframes star-breathe { 0%, 100% { transform: scale(0.78); opacity: 0.65; } 50% { transform: scale(1.08); opacity: 1; } }
  .reply { flex: 1; min-width: 0; padding-top: 3px; display: flex; flex-direction: column; gap: 8px; align-items: flex-start; }
  .working { background: linear-gradient(90deg, var(--text-3), var(--text), var(--text-3)); background-size: 200% 100%; -webkit-background-clip: text; background-clip: text; color: transparent; animation: shimmer 1.8s linear infinite; }
  @keyframes shimmer { from { background-position: 200% 0; } to { background-position: -200% 0; } }

  .think { width: 100%; font-size: 13px; }
  .think summary { display: inline-flex; align-items: center; gap: 7px; cursor: pointer; color: var(--text-3); list-style: none; padding: 2px 0; user-select: none; }
  .think summary::-webkit-details-marker { display: none; }
  .think summary:hover { color: var(--text-2); }
  .chev { width: 7px; height: 7px; border-right: 1.6px solid currentColor; border-bottom: 1.6px solid currentColor; transform: rotate(-45deg); transition: transform 0.15s var(--ease); }
  .think[open] .chev { transform: rotate(45deg); }
  .thought { margin: 6px 0 2px; padding: 2px 0 2px 14px; border-left: 2px solid var(--border-strong); color: var(--text-3); display: flex; flex-direction: column; gap: 8px; max-height: 320px; overflow-y: auto; }
  .steps { margin: 0; padding-left: 18px; line-height: 1.55; }
  .steps b { font-weight: 550; color: var(--text-2); }
  .live-steps { margin: 0 0 8px; font-size: 12.5px; color: var(--text-3); }
  .reasoning { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.55; font-size: 12.5px; }

  .prose { line-height: 1.6; overflow-wrap: anywhere; max-width: 100%; }
  .prose :global(p) { margin: 0 0 8px; }
  .prose :global(p:last-child) { margin-bottom: 0; }
  .prose :global(ul), .prose :global(ol) { margin: 0 0 8px; padding-left: 22px; }
  .prose :global(li) { margin: 2px 0; }
  .prose :global(h4) { margin: 10px 0 4px; font-size: 14.5px; }
  .prose :global(code) { padding: 1px 5px; border-radius: 4px; background: var(--code-bg); font-size: 12.5px; }
  .prose :global(pre) { margin: 0 0 8px; padding: 10px 12px; border-radius: var(--r-sm); background: var(--code-bg); overflow-x: auto; font: 12.5px/1.5 var(--font-mono); }
  .prose :global(pre code) { background: none; padding: 0; color: inherit; }
  .prose :global(.table-wrap) { margin: 4px 0 10px; overflow-x: auto; border: 1px solid var(--border); border-radius: var(--r-sm); }
  .prose :global(table) { width: 100%; border-collapse: collapse; font-size: 13px; line-height: 1.45; }
  .prose :global(th), .prose :global(td) { padding: 7px 10px; text-align: left; vertical-align: top; border-bottom: 1px solid var(--border); }
  .prose :global(th) { font-weight: 600; background: var(--surface-2, var(--hover)); white-space: nowrap; }

  .sources { display: flex; flex-wrap: wrap; gap: 4px 6px; }
  .src { max-width: 260px; padding: 1px 8px; border-radius: var(--r-md); font-size: 11.5px; color: var(--text-2); text-decoration: none; background: var(--hover); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .src:hover { color: var(--text); background: var(--active); }
  .meta { display: flex; flex-wrap: wrap; align-items: center; gap: 2px 6px; font-size: 11.5px; color: var(--text-3); font-variant-numeric: tabular-nums; }
  .meta .model { font-size: 10.5px; letter-spacing: 0.05em; text-transform: uppercase; }
  .meta .model.local { color: var(--c-green); }
  .dot { opacity: 0.6; }

  .composer-wrap { flex: none; padding: 8px 24px 14px; }
  .error { max-width: 760px; margin: 0 auto 8px; font-size: 13px; color: var(--danger); }
  .composer { max-width: 760px; margin: 0 auto; display: flex; flex-direction: column; gap: 2px; padding: 8px 8px 6px 14px; border: 1px solid var(--border-strong); border-radius: var(--r-lg); background: var(--surface);
    transition: border-color .15s var(--ease), box-shadow .15s var(--ease); }
  .composer:focus-within { border-color: color-mix(in srgb, var(--accent) 55%, var(--border-strong)); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 12%, transparent); }
  textarea { flex: 1; resize: none; border: 0; outline: none; background: none; color: var(--text); font: inherit; line-height: 1.5; padding: 4px 0; max-height: 220px; }
  .comp-foot { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .hint { font-size: 12px; }
  .pick { font: inherit; font-size: 12px; color: var(--text-2); background: var(--surface); border: 1px solid var(--border);
          border-radius: var(--r-sm); padding: 2px 6px; max-width: 60%; min-width: 0; text-overflow: ellipsis; cursor: pointer; }
  .pick:hover { background: var(--hover); }
  .grow { flex: 1; }
  .send { flex: none; display: grid; place-items: center; width: 30px; height: 30px; border-radius: var(--r-md); background: var(--accent); color: var(--on-accent); transition: filter .12s, opacity .12s; }
  .send:hover:not(:disabled) { filter: brightness(1.08); }
  .send:disabled { opacity: 0.35; cursor: default; }
  .note { max-width: 760px; margin: 6px auto 0; font-size: 11.5px; text-align: center; }

  @media (max-width: 720px) {
    .bar { margin-top: 44px; }
    .chats { position: absolute; z-index: 30; top: 0; bottom: 0; left: 0; width: min(280px, 82%); background: var(--bg); box-shadow: var(--shadow); }
    .scrim { display: block; position: absolute; inset: 0; z-index: 29; background: rgb(0 0 0 / 0.35); }
    .ideas { grid-template-columns: 1fr; }
    .thread, .composer-wrap { padding-left: 14px; padding-right: 14px; }
    .note { display: none; }
  }
  @media (prefers-reduced-motion: reduce) { .avatar.busy :global(.sparkle), .working, .mark :global(.sparkle) { animation: none; } }
</style>

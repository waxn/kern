<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // Ask about your mail: a chat with the mail assistant (backend/mail/ai_chat.py).
  // The history lives only in this component. It is never stored, so leaving the page clears it.
  import { tick } from 'svelte';
  import { api, ApiError } from '../api.svelte.js';
  import { navLink } from '../router.svelte.js';
  import { renderMarkdown } from '#lib/ai/md.ts';
  import Sparkle from '#lib/ai/Sparkle.svelte';

  const IDEAS = [
    'What is waiting for my reply?',
    'Summarize what came in this week',
    'What do I have on my calendar and task list today?',
    'Any bills or receipts I should look at?',
  ];

  let messages = $state([]); // {role, content, thinking?, steps?, sources?, local?, seconds?}
  let input = $state('');
  let busy = $state(false);
  let error = $state('');
  let scroller = $state(null);
  let box = $state(null);

  function failure(e) {
    if (e instanceof ApiError && e.status === 409) return 'The assistant is busy with another request. Try again in a moment.';
    return (e && e.message) || 'Something went wrong. Try again.';
  }

  async function send(text = input) {
    text = text.trim();
    if (!text || busy) return;
    const at = messages.length;
    messages.push({ role: 'user', content: text });
    input = '';
    grow();
    busy = true;
    error = '';
    await tick();
    scroll();
    try {
      // Only role and content go to the server; the rest is display-only.
      const body = messages.map((m) => ({ role: m.role, content: m.content }));
      const res = await api.post('/ai/chat', { messages: body });
      messages.push({
        role: 'assistant', content: String(res.reply ?? ''), thinking: String(res.thinking ?? ''),
        steps: res.steps || [], sources: res.sources || [], local: !!res.local, seconds: res.seconds,
      });
    } catch (e) {
      // Drop the unanswered question and give the text back, so the turns stay alternating.
      messages.splice(at);
      if (!input.trim()) input = text;
      error = failure(e);
      await tick();
      grow();
    } finally {
      busy = false;
      await tick();
      scroll();
      box?.focus();
    }
  }

  function scroll() {
    if (scroller) scroller.scrollTo({ top: scroller.scrollHeight, behavior: 'smooth' });
  }
  // The box is as tall as what is typed in it, up to a limit.
  function grow() {
    if (!box) return;
    box.style.height = 'auto';
    box.style.height = Math.min(box.scrollHeight, 200) + 'px';
  }
  function onKey(e) {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send();
    }
  }
  function clear() {
    if (busy) return;
    messages = [];
    error = '';
  }
  const hasThought = (m) => !!(m.thinking || m.steps?.length);
  function thoughtTitle(m) {
    const n = m.steps?.length || 0;
    const secs = m.seconds >= 1 ? `Thought for ${Math.round(m.seconds)}s` : 'Thinking';
    return n ? `${secs} · ${n} step${n === 1 ? '' : 's'}` : secs;
  }
</script>

<div class="page">
  <header>
    <span class="logo"><Sparkle size={18} /></span>
    <div class="title">
      <h1>Ask mail</h1>
      <p>Private: answers come from your own model and nothing is saved.</p>
    </div>
    <button class="btn ghost" onclick={clear} disabled={busy || !messages.length}>New chat</button>
  </header>

  <div class="log" bind:this={scroller} aria-live="polite">
    <div class="col">
      {#if !messages.length}
        <div class="hello">
          <span class="big"><Sparkle size={30} /></span>
          <h2>What do you want to know?</h2>
          <p>I can search your mail, read conversations, and check your calendar and tasks.</p>
          <div class="ideas">
            {#each IDEAS as idea (idea)}
              <button class="idea" onclick={() => send(idea)}>{idea}</button>
            {/each}
          </div>
        </div>
      {/if}

      {#each messages as m, i (i)}
        {#if m.role === 'user'}
          <div class="turn user"><div class="bubble">{m.content}</div></div>
        {:else}
          <div class="turn bot">
            <span class="avatar"><Sparkle size={15} /></span>
            <div class="body">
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
              <span class="badge" class:local={m.local} title={m.local ? 'Answered on a machine you run' : 'Answered by a hosted model'}>{m.local ? 'Local model' : 'Hosted model'}</span>
            </div>
          </div>
        {/if}
      {/each}

      {#if busy}
        <div class="turn bot">
          <span class="avatar spin"><Sparkle size={15} /></span>
          <div class="body"><span class="working">Searching your mail and thinking…</span></div>
        </div>
      {/if}
    </div>
  </div>

  <div class="dock">
    {#if error}<p class="error" role="alert">{error}</p>{/if}
    <form class="composer" onsubmit={(e) => { e.preventDefault(); send(); }}>
      <textarea bind:this={box} rows="1" bind:value={input} oninput={grow} onkeydown={onKey}
                placeholder="Ask about your mail, calendar or tasks" aria-label="Question"></textarea>
      <button class="send" type="submit" disabled={busy || !input.trim()} aria-label="Send" title="Send (Enter)">
        <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7" /></svg>
      </button>
    </form>
    <p class="fine">Enter to send · Shift+Enter for a new line</p>
  </div>
</div>

<style>
  .page { flex: 1; min-height: 0; width: 100%; height: 100%; display: flex; flex-direction: column; }
  header { display: flex; align-items: center; gap: 12px; padding: 16px 28px 12px; border-bottom: 1px solid var(--border); }
  @media (max-width: 760px) { header { padding: 52px 14px 10px; } }
  .logo { display: grid; place-items: center; width: 34px; height: 34px; border-radius: 10px; border: 1px solid var(--border-strong); background: var(--surface); }
  .title { flex: 1; min-width: 0; }
  h1 { font-size: 16px; font-weight: 650; margin: 0; }
  .title p { margin: 1px 0 0; font-size: 12.5px; color: var(--text-3); }

  .log { flex: 1; min-height: 0; overflow-y: auto; }
  .col { max-width: 760px; margin: 0 auto; padding: 24px 24px 12px; display: flex; flex-direction: column; gap: 22px; min-height: 100%; box-sizing: border-box; }
  @media (max-width: 760px) { .col { padding: 18px 14px 8px; } }

  .hello { margin: auto; text-align: center; display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 24px 0; }
  .big { display: grid; place-items: center; width: 56px; height: 56px; border-radius: 16px; border: 1px solid var(--border-strong); background: var(--surface); margin-bottom: 6px; }
  .hello h2 { margin: 0; font-size: 20px; font-weight: 650; letter-spacing: -0.01em; }
  .hello p { margin: 0 0 12px; color: var(--text-2); font-size: 14px; max-width: 380px; line-height: 1.5; }
  .ideas { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; max-width: 560px; }
  .idea { padding: 8px 13px; border-radius: 18px; border: 1px solid var(--border-strong); background: var(--surface); font-size: 13px; color: var(--text-2); text-align: left; transition: border-color 0.15s, color 0.15s; }
  .idea:hover { border-color: var(--accent); color: var(--text); }

  .turn { display: flex; gap: 12px; }
  .turn.user { justify-content: flex-end; }
  .bubble { max-width: 85%; padding: 9px 14px; border-radius: 16px 16px 4px 16px; background: var(--surface-2); line-height: 1.5; white-space: pre-wrap; overflow-wrap: anywhere; }
  .avatar { flex: none; display: grid; place-items: center; width: 28px; height: 28px; border-radius: 8px; border: 1px solid var(--border-strong); background: var(--surface); margin-top: 1px; }
  .avatar.spin :global(.sparkle) { animation: spin 1.6s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }
  .body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; align-items: flex-start; padding-top: 2px; }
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
  .steps span { margin-left: 2px; }
  .reasoning { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.55; font-size: 12.5px; }

  .prose { line-height: 1.62; overflow-wrap: anywhere; max-width: 100%; }
  .prose :global(p) { margin: 0 0 9px; }
  .prose :global(p:last-child) { margin-bottom: 0; }
  .prose :global(ul), .prose :global(ol) { margin: 0 0 9px; padding-left: 22px; }
  .prose :global(li) { margin: 2px 0; }
  .prose :global(h4) { margin: 12px 0 4px; font-size: 14.5px; }
  .prose :global(code) { padding: 1px 5px; border-radius: 4px; background: var(--code-bg); font-size: 12.5px; }
  .prose :global(pre) { margin: 0 0 9px; padding: 10px 12px; border-radius: 8px; background: var(--code-bg); overflow-x: auto; font: 12.5px/1.5 var(--font-mono); }
  .prose :global(pre code) { background: none; padding: 0; }

  .sources { display: flex; flex-wrap: wrap; gap: 6px; }
  .src { max-width: 260px; padding: 3px 10px; border-radius: 12px; border: 1px solid var(--border-strong); font-size: 12px; color: var(--text-2); text-decoration: none; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .src:hover { color: var(--text); border-color: var(--accent); }
  .badge { font-size: 10.5px; letter-spacing: 0.05em; text-transform: uppercase; color: var(--text-3); }
  .badge.local { color: var(--c-green); }

  .dock { max-width: 760px; width: 100%; margin: 0 auto; padding: 4px 24px 14px; box-sizing: border-box; }
  @media (max-width: 760px) { .dock { padding: 4px 12px 10px; } }
  .error { margin: 0 0 8px; font-size: 13px; color: var(--danger); }
  .composer { display: flex; align-items: flex-end; gap: 8px; padding: 8px 8px 8px 16px; border-radius: 24px; border: 1px solid var(--border-strong); background: var(--surface); box-shadow: 0 2px 10px rgb(0 0 0 / 0.12); transition: border-color 0.15s; }
  .composer:focus-within { border-color: color-mix(in srgb, var(--accent) 65%, var(--border-strong)); }
  .composer textarea { flex: 1; min-width: 0; resize: none; border: 0; outline: 0; background: none; font: inherit; font-size: 14.5px; line-height: 1.5; padding: 6px 0; max-height: 200px; color: var(--text); }
  .send { flex: none; display: grid; place-items: center; width: 34px; height: 34px; border-radius: 50%; background: var(--accent); color: #17130c; transition: opacity 0.15s, transform 0.1s; }
  .send:hover:not(:disabled) { filter: brightness(1.08); }
  .send:active:not(:disabled) { transform: scale(0.94); }
  .send:disabled { opacity: 0.35; cursor: default; }
  .fine { margin: 6px 0 0; text-align: center; font-size: 11.5px; color: var(--text-3); }
  @media (max-width: 760px) { .fine { display: none; } }
  @media (prefers-reduced-motion: reduce) { .avatar.spin :global(.sparkle), .working { animation: none; } }
</style>

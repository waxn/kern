<script>
  // @ts-nocheck: plain JavaScript (like the rest of mail).
  // Ask about your mail: a chat with the mail assistant (backend/mail/ai_chat.py).
  // The history lives only in this component. It is never stored, so leaving the page clears it.
  import { tick } from 'svelte';
  import { api, ApiError } from '../api.svelte.js';
  import { navLink } from '../router.svelte.js';
  import { renderMarkdown } from '#lib/ai/md.ts';

  let messages = $state([]); // {role, content, sources?, local?}
  let input = $state('');
  let busy = $state(false);
  let error = $state('');
  let scroller = $state(null);

  function failure(e) {
    if (e instanceof ApiError && e.status === 409) return 'The assistant is busy with another request. Try again in a moment.';
    return (e && e.message) || 'Something went wrong. Try again.';
  }

  async function send() {
    const text = input.trim();
    if (!text || busy) return;
    const at = messages.length;
    messages.push({ role: 'user', content: text });
    input = '';
    busy = true;
    error = '';
    await tick();
    scroll();
    try {
      // Only role and content go to the server; sources and the local flag are display-only.
      const body = messages.map((m) => ({ role: m.role, content: m.content }));
      const res = await api.post('/ai/chat', { messages: body });
      messages.push({ role: 'assistant', content: String(res.reply ?? ''), sources: res.sources || [], local: !!res.local });
    } catch (e) {
      // Drop the unanswered question and give the text back, so the turns stay alternating.
      messages.splice(at);
      input = text;
      error = failure(e);
    } finally {
      busy = false;
      await tick();
      scroll();
    }
  }

  function scroll() {
    if (scroller) scroller.scrollTop = scroller.scrollHeight;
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
</script>

<div class="mail-page">
  <div class="inner">
    <header>
      <h1>Ask mail</h1>
      <button class="btn small ghost" onclick={clear} disabled={busy || !messages.length}>New chat</button>
    </header>
    <p class="sub faint">Ask about your conversations. Answers cite the threads they came from. This chat is kept only on this page.</p>

    <div class="log" bind:this={scroller} aria-live="polite">
      {#if !messages.length}
        <p class="faint empty">For example: “What did Sam say about the invoice?” or “Which threads are waiting for my reply?”</p>
      {/if}
      {#each messages as m, i (i)}
        {#if m.role === 'user'}
          <div class="turn user"><div class="bubble">{m.content}</div></div>
        {:else}
          <div class="turn assistant">
            <div class="meta">
              <span class="badge" class:local={m.local} title={m.local ? 'Answered on this machine' : 'Answered by a hosted model'}>{m.local ? 'local' : 'hosted'}</span>
            </div>
            <div class="bubble md">{@html renderMarkdown(m.content)}</div>
            {#if m.sources?.length}
              <ul class="sources" aria-label="Sources">
                {#each m.sources as s (s.thread_id)}
                  <li><a href={`/mail/all/t/${s.thread_id}`} use:navLink>{s.subject || '(no subject)'}</a></li>
                {/each}
              </ul>
            {/if}
          </div>
        {/if}
      {/each}
      {#if busy}
        <div class="turn assistant"><div class="bubble faint"><span class="spinner tiny"></span> Thinking…</div></div>
      {/if}
    </div>

    {#if error}
      <p class="error" role="alert">{error}</p>
    {/if}

    <form class="composer" onsubmit={(e) => { e.preventDefault(); send(); }}>
      <textarea rows="2" bind:value={input} onkeydown={onKey} disabled={busy}
                placeholder="Ask about your mail" aria-label="Question about your mail"></textarea>
      <button class="btn primary" type="submit" disabled={busy || !input.trim()}>Ask</button>
    </form>
  </div>
</div>

<style>
  .mail-page { flex: 1; min-height: 0; width: 100%; height: 100%; display: flex; flex-direction: column; }
  .inner { max-width: 760px; width: 100%; margin: 0 auto; padding: 36px 40px 24px; display: flex; flex-direction: column; flex: 1; min-height: 0; box-sizing: border-box; }
  @media (max-width: 760px) { .inner { padding: 48px 16px 16px; } }
  header { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
  h1 { font-size: 22px; font-weight: 650; letter-spacing: -0.01em; margin: 0; }
  .sub { margin: 4px 0 16px; font-size: 13px; }
  .log { flex: 1; min-height: 120px; overflow-y: auto; display: flex; flex-direction: column; gap: 14px; padding-right: 4px; }
  .empty { margin: auto; text-align: center; max-width: 420px; line-height: 1.5; }
  .turn { display: flex; flex-direction: column; gap: 4px; }
  .turn.user { align-items: flex-end; }
  .turn.assistant { align-items: flex-start; }
  .bubble { max-width: 92%; padding: 10px 14px; border-radius: var(--radius-lg, 12px); background: var(--bg-elev); border: 1px solid var(--card-border, var(--line)); line-height: 1.55; white-space: pre-wrap; word-break: break-word; }
  .turn.user .bubble { background: var(--accent-soft, var(--bg-sunken)); white-space: pre-wrap; }
  .bubble.md { white-space: normal; }
  .bubble.md :global(p) { margin: 0 0 8px; }
  .bubble.md :global(p:last-child) { margin-bottom: 0; }
  .bubble.md :global(code) { font-size: 12.5px; }
  .bubble.md :global(pre) { overflow-x: auto; }
  .meta { display: flex; gap: 6px; }
  .badge { font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.06em; padding: 1px 6px; border-radius: 999px; color: var(--text-3); border: 1px solid var(--line); }
  .badge.local { color: var(--accent-ink); border-color: var(--accent-ink); }
  .sources { list-style: none; margin: 2px 0 0; padding: 0; display: flex; flex-direction: column; gap: 2px; font-size: 13px; }
  .sources a { color: var(--accent-ink); text-decoration: none; }
  .sources a:hover { text-decoration: underline; }
  .error { color: var(--warn); font-size: 13px; margin: 10px 0 0; }
  .composer { display: flex; gap: 8px; align-items: flex-end; margin-top: 12px; }
  .composer textarea { flex: 1; resize: vertical; min-height: 44px; font: inherit; padding: 8px 10px; border-radius: var(--radius, 8px); border: 1px solid var(--line); background: var(--bg-elev); color: var(--text); }
  .composer textarea:disabled { opacity: 0.6; }
</style>

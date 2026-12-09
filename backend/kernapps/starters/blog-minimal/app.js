// Tiny blog renderer: posts/index.json lists posts, posts/<slug>.md holds each one (front matter + Markdown).
const root = document.getElementById('root');
const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const inline = (s) => esc(s)
	.replace(/`([^`]+)`/g, '<code>$1</code>')
	.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
	.replace(/\*([^*]+)\*/g, '<em>$1</em>')
	.replace(/!\[([^\]]*)\]\((https?:[^)\s]+|[\w./-]+)\)/g, '<img alt="$1" src="$2">')
	.replace(/\[([^\]]+)\]\((https?:[^)\s]+|[\w./#-]+)\)/g, '<a href="$2">$1</a>');
function md(src) {
	const out = []; let list = null, code = null, para = [];
	const flush = () => { if (para.length) out.push('<p>' + inline(para.join(' ')) + '</p>'); para = []; };
	const close = () => { if (list) out.push(`</${list}>`); list = null; };
	for (const line of src.split('\n')) {
		if (code !== null) { if (line.startsWith('```')) { out.push('<pre><code>' + esc(code.join('\n')) + '</code></pre>'); code = null; } else code.push(line); continue; }
		if (line.startsWith('```')) { flush(); close(); code = []; continue; }
		let m;
		if (!line.trim()) { flush(); close(); }
		else if ((m = line.match(/^(#{1,4})\s+(.*)/))) { flush(); close(); out.push(`<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`); }
		else if ((m = line.match(/^>\s?(.*)/))) { flush(); close(); out.push('<blockquote>' + inline(m[1]) + '</blockquote>'); }
		else if ((m = line.match(/^\s*([-*]|\d+\.)\s+(.*)/))) { flush(); const t = /\d/.test(m[1]) ? 'ol' : 'ul'; if (list !== t) { close(); out.push(`<${t}>`); list = t; } out.push('<li>' + inline(m[2]) + '</li>'); }
		else if (/^---+$/.test(line.trim())) { flush(); close(); out.push('<hr>'); }
		else para.push(line.trim());
	}
	flush(); close();
	return out.join('\n');
}
const fmt = (d) => { const t = new Date(d + 'T12:00:00'); return isNaN(t) ? d : t.toLocaleDateString(undefined, { year: 'numeric', month: 'long', day: 'numeric' }); };
async function list() {
	const posts = await (await fetch('posts/index.json', { cache: 'no-cache' })).json();
	posts.sort((a, b) => (b.date || '').localeCompare(a.date || ''));
	document.title = document.getElementById('home').textContent;
	root.innerHTML = posts.length ? posts.map((p) => `<article class="card"><time>${esc(fmt(p.date))}</time><h2><a href="#/${p.slug}">${esc(p.title)}</a></h2><p>${esc(p.summary || '')}</p></article>`).join('')
		: '<p class="empty">No posts yet. Write the first one in the Blog tab.</p>';
}
async function post(slug) {
	const r = await fetch(`posts/${encodeURIComponent(slug)}.md`, { cache: 'no-cache' });
	if (!r.ok) { root.innerHTML = '<p class="empty">Post not found. <a href="./">Back</a></p>'; return; }
	const text = await r.text();
	const m = text.match(/^---\s*\n([\s\S]*?)\n---\s*\n?/);
	const meta = {}; (m ? m[1] : '').split('\n').forEach((l) => { const i = l.indexOf(':'); if (i > 0) meta[l.slice(0, i).trim()] = l.slice(i + 1).trim(); });
	document.title = (meta.title || slug) + ' · ' + document.getElementById('home').textContent;
	root.innerHTML = `<article class="post"><a class="back" href="./">← All posts</a><time>${esc(fmt(meta.date || ''))}</time><h1>${esc(meta.title || slug)}</h1>${md(m ? text.slice(m[0].length) : text)}</article>`;
	window.scrollTo(0, 0);
}
function route() { const s = location.hash.replace(/^#\/?/, ''); (s ? post(s) : list()).catch(() => (root.innerHTML = '<p class="empty">Could not load posts.</p>')); }
addEventListener('hashchange', route); route();

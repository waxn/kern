// Copy text, also where navigator.clipboard is missing: Kern often runs on plain http://server:port,
// which browsers don't count as a secure context, so the old copy command is the fallback there.
export async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Denied (no focus, a permission policy): try the old way.
    }
  }
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0;pointer-events:none';
  document.body.appendChild(ta);
  const had = document.activeElement;
  ta.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } catch {
    ok = false;
  }
  ta.remove();
  if (had && had instanceof HTMLElement) had.focus({ preventScroll: true });
  return ok;
}

// Copy a one-time code and say so (or say what to do instead).
export async function copyCode(code, toast) {
  const ok = await copyText(code);
  toast(ok ? `Copied ${code}` : `Couldn't copy: the code is ${code}`, ok ? {} : { kind: 'error' });
  return ok;
}

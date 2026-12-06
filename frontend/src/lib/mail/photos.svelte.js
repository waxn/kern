// @ts-nocheck: plain JavaScript (like the rest of mail).
// Which addresses have a contact picture (address -> version), asked for once and shared by
// every avatar, so lists never request pictures that don't exist.
import { api } from './api.svelte.js';

export const photos = $state({ map: {}, ready: false });
export const contactsUi = $state({ open: null }); // a contact id the Contacts page should show

let loadedAt = 0;
export async function loadPhotos(force = false) {
  if (!force && Date.now() - loadedAt < 60_000) return;
  loadedAt = Date.now();
  try {
    photos.map = await api.get('/avatars');
    photos.ready = true;
  } catch {
    loadedAt = 0;
  }
}

/**
 * The picture for `addr`: its own, or with `brand` (the message passed DMARC for its domain, see
 * mail/brand.py) the company's logo, kept under "@domain". Never the logo without `brand`.
 */
export function photoUrl(addr, version, brand = false) {
  const a = (addr || '').toLowerCase();
  let key = a;
  let v = version || photos.map[a];
  if (!v && brand) {
    key = '@' + a.split('@').pop();
    v = photos.map[key];
  }
  return v ? `/api/mail/avatar?a=${encodeURIComponent(key)}&v=${v}` : '';
}

// Opening mail from someone without a picture asks the server to look now (once a session per
// address), then checks back while the lookup runs in the mail worker.
const wanted = new Set();
export function wantPhoto(addr) {
  const a = (addr || '').toLowerCase();
  if (!a.includes('@') || wanted.has(a)) return;
  wanted.add(a);
  api.post('/avatar/want', { addr: a }).then(() => {
    for (const ms of [5_000, 15_000]) setTimeout(() => { if (!photos.map[a]) loadPhotos(true); }, ms);
  }).catch(() => {});
}

/** A chosen file as a square picture of at most 256px, so any photo fits the server's limit. */
export async function squarePicture(file, size = 256) {
  const img = await createImageBitmap(file);
  const side = Math.min(img.width, img.height);
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = Math.min(size, side);
  canvas.getContext('2d').drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((done) => canvas.toBlob(done, 'image/png'));
  return new File([blob], 'photo.png', { type: 'image/png' });
}

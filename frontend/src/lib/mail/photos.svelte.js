// @ts-nocheck: plain JavaScript (like the rest of mail).
// Which addresses have a contact picture (address -> version), asked for once and shared by
// every avatar, so lists never request pictures that don't exist.
import { api } from './api.svelte.js';

export const photos = $state({ map: {} });
export const contactsUi = $state({ open: null }); // a contact id the Contacts page should show

let loadedAt = 0;
export async function loadPhotos(force = false) {
  if (!force && Date.now() - loadedAt < 60_000) return;
  loadedAt = Date.now();
  try {
    photos.map = await api.get('/avatars');
  } catch {
    loadedAt = 0;
  }
}

export function photoUrl(addr, version) {
  const a = (addr || '').toLowerCase();
  const v = version ?? photos.map[a];
  return v ? `/api/mail/avatar?a=${encodeURIComponent(a)}&v=${v}` : '';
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

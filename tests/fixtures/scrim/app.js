export function mount(el) {
  el.innerHTML =
    '<video controls playsinline src="playlist.m3u8"></video>' +
    '<p class="live-badge">Jetzt live</p>';
}

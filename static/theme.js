// Loaded before the page draws, so it opens in the right colours: this browser's last
// theme choice (app.js keeps it in step with the account's setting under My account).
// "system" follows the device's light or dark mode (see the palettes in style.css).
try {
  document.documentElement.dataset.theme = localStorage.getItem('parts-theme') || 'system';
} catch {
  document.documentElement.dataset.theme = 'system';
}

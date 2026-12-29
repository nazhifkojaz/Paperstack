// Runs before the page is drawn. src/theme.ts changes the same setting later.
;(function () {
  var theme
  try {
    theme = localStorage.getItem('theme')
  } catch {
    // Storage can be switched off in the browser.
  }
  if (theme !== 'dark' && theme !== 'light') {
    theme = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  }
  document.documentElement.dataset.theme = theme
})()

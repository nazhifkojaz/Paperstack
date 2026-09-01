// The two faces used only by /login and /welcome.
//
// Self-hosted via @fontsource rather than a font CDN — these screens are the
// one reader-facing brand moment and should not block on a third-party origin.
//
// Imported from the auth screens rather than from main.tsx purely for
// co-location: the @font-face rules live next to the only code that uses them.
// It is NOT a download saving — @font-face is declarative and the browser
// fetches a woff2 only when rendered text actually uses that family, so a user
// on /library never fetched these either way. What it does buy is a smaller
// main bundle, since LoginPage moved into a lazy chunk along with it.
import '@fontsource-variable/newsreader'
import '@fontsource/courier-prime/400.css'

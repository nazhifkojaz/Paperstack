/** The first version of Paperstack had this address before, and kept its logins in the
 *  browser. Nothing here reads them, so they shouldn't lie around. */
export function removeLeftovers() {
  try {
    localStorage.removeItem('paperstack-auth')
    localStorage.removeItem('paperstack-onboarding')
  } catch {
    // Storage can be switched off in the browser. Then there is nothing in it either.
  }
}

# The Owner signs in to ESPN on the phone, through a browser on the PC

Connecting a private ESPN league needed two cookies copied from a desktop browser's developer tools, entered at localhost on the PC. The Owner is often away from the PC and asked for a link that opens a sign-in and does the rest (2026-12-25). ESPN has no sign-in for other sites, and a phone's browser neither shows these cookies nor lets our page read them.

## Decisions
- **ESPN's own page, shown as pictures.** `fp/league/signin.py` opens `espn.com/login` in a browser without a window on the PC. `web/espn-signin.html` shows pictures of it and sends taps and typing back. When both cookies are there the league is connected the same way as before.
- **The Owner signs in, not the site.** No password is asked for, filled in, stored or logged by us. The typing does pass through our server on its way to ESPN's page.
- **No tricks against bot checks** (ADR 0006). It is a plain Chrome that says what it is. A puzzle or an emailed code is for the Owner to answer. If ESPN refuses such a browser, the cookies can still be entered at localhost.
- **Who may use it:** the PC itself and devices on the Owner's Tailscale network, whose proxy names the user and encrypts the way. The home network is refused, because it reaches the site unencrypted. Each sign-in has its own random token, one is open at a time, and it closes after 10 minutes.
- Entering the cookies by hand, choosing a team and removing a league stay on the PC only.

## Consequences
- Playwright is now a requirement of the site on Python 3.10 and newer, not only of some tests. It uses the installed Chrome or Edge. On 3.9 (the Mac) it may not install, so the sign-in only works where the site runs on a newer Python, like the PC.
- Anyone the Owner lets into the Tailscale network could open a sign-in page, but not see the saved cookies.

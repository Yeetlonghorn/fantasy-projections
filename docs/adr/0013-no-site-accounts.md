# No site accounts; settings live in the browser

The site has one user and is already private over Tailscale, so the League team does league sync (Sleeper by username, ESPN private leagues via the Owner's espn_s2/SWID cookies stored locally and never committed) instead of a login system; a simple password lock is optional. Owner asked for cookies for settings; we use browser localStorage instead, which persists the same way without sending settings to the server.

# Run on your PC, open it from your phone anywhere (Tailscale)

Your PC runs the site. Tailscale gives your devices a private network, so only you can open it.

## 1. Start the site (every time)
Double-click **`start.bat`** in the `fantasy-projections` folder. It pulls the latest code, installs packages,
loads the current week (auto-detected), opens your browser at http://localhost:8000, and keeps the odds fresh on game days (NFL from 6 AM, NBA from noon, or 6 AM when the first tip is before 3 PM, extra refreshes just before each game).
Leave the black window open. Close it to stop.

## 2. Tailscale (one time, ~5 min)
1. **PC:** PowerShell → `winget install --id Tailscale.Tailscale -e`, then open Tailscale from the Start menu and sign in
   (Google/Microsoft/GitHub all work).
2. **Phone:** install the Tailscale app (App Store / Play Store), sign in with the **same account**, turn it on.
3. **PC, PowerShell (new window):**
   ```powershell
   tailscale serve --bg 8000
   ```
   The first time it may print a link to enable HTTPS for your account: open it, click enable, run the command again.
   It prints your private address, like `https://your-pc.tail1234.ts.net`. This setting survives reboots.
4. **Phone:** open that address (bookmark it / add to home screen). Works on cellular too, as long as Tailscale is on.

## 3. Keep it available
- Settings → System → Power → *When plugged in, put my device to sleep after* → **Never**.
- Auto-start on login: press Win+R, type `shell:startup`, Enter, and put a **shortcut** to `start.bat` in that folder.

## Troubleshooting
- Phone says it can't connect: is the `start.bat` window open on the PC, and is Tailscale on on both devices?
- `tailscale` not recognized: close and reopen PowerShell after installing.
- To stop sharing: `tailscale serve --https=443 off`.

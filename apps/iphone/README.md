# Pitwall on iPhone

This Expo client lists the lanes from the private Pitwall server on your Mac. It opens the shared web terminal in an iOS WebView. Enable control on the Mac to type into the selected lane. The native app uses the same server and Tailscale access as Safari.

[Watch the mobile web walkthrough](../../preview/pitwall-mobile.mp4) for a request, a terminal reply and a review. The video uses synthetic data.

When one terminal source is unavailable, the connection label names it and the available lanes stay visible. If the Mac stops responding, the app keeps the last lane list visible while it retries. Returning to the app checks the workspace immediately.

Tap **New agent** to search the Mac's available projects and agents. After the agent checks in, **Open terminal** opens its output. An optional first prompt is available in **Reply**.

Use **Find lanes** to search by lane name, project, workspace, agent, or status. You can combine search with a filter such as **Needs you** or **Favorites**. The app keeps your search and filter when you return from a terminal. **Unread** includes completed work with a background watcher, shown as **Unread · Monitoring**. **Review** opens the shared web queue. A result stays in **To review** until you mark that result reviewed.

1. Run [Pitwall mobile with Tailscale Serve](../../README.md#use-pitwall-on-mobile). Open its HTTPS address on the phone to verify access.
2. With Node 22.13+ on the 22 line, 24.3+ on the 24 line, or 26 or newer, install dependencies in this directory and give the development build that exact HTTPS origin.

   ```sh
   npm ci
   printf '%s\n' 'EXPO_PUBLIC_PITWALL_URL=https://YOUR_MAC.YOUR_TAILNET.ts.net' > .env.local
   npm run ios -- --device
   ```

3. In the app, open a lane and tap **Reply** to type or use the microphone on the iPhone keyboard. Use **Insert text** to review the reply in the terminal, then press **Enter** to submit. The app keeps up to 16 lane drafts on the device, including after closing or reopening the app. **Check insertion** can recover an interrupted confirmation when you reopen the lane. Clear an editable reply field to remove its draft. After switching away, the app reconnects in read-only mode. Tap **Enable input** to keep typing. A terminal opened for a pending request returns to read-only when the request changes. Open the current request to send another answer.
4. With control enabled on the Mac, open **Saved agents** from the app's workspace and choose **Resume**. If the confirmation is interrupted, reopen **Saved agents** and use **Check status** to check the original request.

The device build uses local Xcode signing and an iPhone with Developer Mode. The app expects an HTTPS origin with no path. Set the bundle identifier in `app.json` if you sign a separate build. Agent alerts are available in the Home Screen web app. Native notifications and Live Activities are future work.

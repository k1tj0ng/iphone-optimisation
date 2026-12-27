# WebDriverAgent Setup (macOS + iPhone, iOS 18+/27)

One-time setup for the WDA **Control Backend** ([ADR 0001](./adr/0001-wda-backend-for-background-control.md)).

> **Security:** WDA has no authentication. While it runs, anyone on the same network can read and control the iPhone on port 8100. Use it only on a trusted network and stop it after the run.

## 1. Xcode

Install Xcode from the Mac App Store, open it once, then:

```sh
sudo xcode-select -s /Applications/Xcode.app/Contents/Developer
```

Sign in under **Xcode > Settings > Accounts**. A free Apple ID signs WDA for 7 days; a paid Apple Developer account for 1 year.

## 2. iPhone

1. Connect the iPhone by USB and tap **Trust This Computer**.
2. Enable **Settings > Privacy & Security > Developer Mode** (the iPhone restarts).
3. In **Xcode > Window > Devices and Simulators**, select the iPhone and tick **Connect via network**.
4. Turn on **Settings > Developer > Enable UI Automation**.

## 3. Sign and run WebDriverAgent

Clone it outside this repository:

```sh
git clone https://github.com/appium/WebDriverAgent.git ~/WebDriverAgent
open ~/WebDriverAgent/WebDriverAgent.xcodeproj
```

On the **WebDriverAgentRunner** target, under **Signing & Capabilities**, set your Team and a unique Bundle Identifier. Select the iPhone as the destination and run the tests (`Cmd+U`), or from the terminal:

```sh
xcodebuild test -project ~/WebDriverAgent/WebDriverAgent.xcodeproj \
  -scheme WebDriverAgentRunner -destination 'platform=iOS,name=<device-name>' \
  -allowProvisioningUpdates
```

With a free Apple ID, the first launch needs the developer profile trusted under **Settings > General > VPN & Device Management**.

The test keeps running: that is the WDA server. Stopping it stops WDA. When it is up, the log prints `ServerURLHere->...<-ServerURLHere`.

## 4. Connect

**Wi-Fi (primary).** Unplug USB. If WDA stopped, run the step 3 command again (the iPhone stays visible to Xcode over the network). Add to `.env` in this repository (gitignored; never commit the address):

```sh
WDA_WIFI_URL=http://<iphone-lan-ip>:8100
```

**USB (fallback).** With the cable connected, keep this running in another terminal:

```sh
uv run pymobiledevice3 usbmux forward 8100 8100
```

The client tries Wi-Fi first, then `http://127.0.0.1:8100` (override with `WDA_USB_URL`).

## 5. Verify

```sh
uv run python -m custom_mcp.wda.doctor
```

Exit code 0 means WDA answered; the output names the transport (`wifi` or `usb`). Add `--json` for machine-readable output.

When the 7-day signature expires, repeat step 3.

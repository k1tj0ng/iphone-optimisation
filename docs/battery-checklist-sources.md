# Battery Checklist v1 — Sources & Rationale

Sources and reasoning behind each item in `checklist/battery-v1.yaml`.

---

Apple links were fetched on 2026-12-26 and returned HTTP 200 with the titles shown. The iPhone User Guide links serve the latest iOS version, so iOS 18 wording may differ.

Anything marked "project heuristic" or "unverified" has no external source. No third-party measurements are cited. Impact tiers are project judgement.

---

## Primary Sources

| Ref | Source |
|-----|--------|
| A1 | Apple: [iPhone battery and performance](https://support.apple.com/en-us/101575) |
| A2 | Apple: [Batteries - Maximizing Performance](https://www.apple.com/batteries/maximizing-performance/) |
| A3 | Apple: [If the battery in your iPhone or iPad drains too quickly](https://support.apple.com/en-us/120745) |
| A4 | Apple: [Use 5G with your iPhone](https://support.apple.com/en-us/108383) |
| A5 | Apple: [Adjust the brightness and color temperature on your iPhone or iPad](https://support.apple.com/en-us/109351) |
| A6 | Apple: [Change iPhone keyboard sounds or haptics](https://support.apple.com/en-us/102463) |
| A7 | Apple: [About privacy and Location Services in iOS, iPadOS, and watchOS](https://support.apple.com/en-us/102515) |
| G1 | Apple: [Understand your iPhone battery usage and health](https://support.apple.com/guide/iphone/understand-iphone-battery-usage-health-iphd453d043a/ios) |
| G2 | Apple: [Save battery life with Power Modes on iPhone](https://support.apple.com/guide/iphone/save-battery-life-with-power-modes-on-iphone-iphcab9aecd1/ios) |
| G3 | Apple: [Keep the iPhone display on longer](https://support.apple.com/guide/iphone/keep-the-iphone-display-on-longer-iph7117338a8/ios) |
| G4 | Apple: [Adjust the screen brightness and color on iPhone](https://support.apple.com/guide/iphone/adjust-screen-brightness-color-balance-iph60ba71065/ios) |
| G5 | Apple: [Add and remove email accounts on iPhone](https://support.apple.com/guide/iphone/add-and-remove-email-accounts-iph44d1ae58a/ios) |
| G6 | Apple: [View or change cellular data settings on iPhone](https://support.apple.com/guide/iphone/view-or-change-cellular-data-settings-iph3dd5f213/ios) |
| G7 | Apple: [Control the location information you share on iPhone](https://support.apple.com/guide/iphone/control-the-location-information-you-share-iph3dd5f9be/ios) |
| G8 | Apple: [Change iPhone sounds and vibrations](https://support.apple.com/guide/iphone/change-sounds-and-vibrations-iph07c867f28/ios) |
| G9 | Apple: [Change notification settings on iPhone](https://support.apple.com/guide/iphone/change-notification-settings-iph7c3d96bab/ios) |

---

## Item-by-Item Rationale

### `battery_health` (high, apply_safe: false)
**Sources:** A1, A3, G1

Path is Battery Health on iPhone 15 or later and Battery Health & Charging on iPhone 14 or earlier (A3, G1). A1 gives the design figure of 80% capacity at 500 cycles (iPhone 14 and earlier) or 1000 cycles (iPhone 15). Using 80% as the degraded flag is a project threshold.

### `battery_usage_by_app` (high, apply_safe: false)
**Sources:** A3, G1

G1 describes View All Battery Usage and the on-screen and background details. The iOS 18 layout (Last 24 Hours tab) is not covered by the current page and needs on-device confirmation.

### `auto_brightness` (high, apply_safe: true)
**Sources:** A2, G4

A2 recommends Auto-Brightness and gives the Accessibility path. G4: turning it off may increase power consumption.

### `auto_lock` (high, apply_safe: true)
**Sources:** G3

G3 gives the path and says delaying or preventing Auto-Lock may increase power consumption. The 1-minute target is a project heuristic.

### `always_on_display` (high, apply_safe: true)
**Sources:** A5, G3

G3 and A5 give the path and on/off behaviour. A5 notes the refresh rate drops as low as 1 Hz. No Apple figure for battery cost; the Off target is project judgement.

### `true_tone` (medium, apply_safe: true)
**Sources:** A5, G4

Sources cover the feature and path only. Battery effect is unverified.

### `background_app_refresh` (high, apply_safe: true)
**Sources:** A2, A3

A2 recommends turning it off or choosing Wi-Fi / Wi-Fi & Cellular Data. A3 lists it among features Low Power Mode reduces. Preferring Wi-Fi is a project compromise.

### `mail_fetch` (high, apply_safe: false)
**Sources:** A2, G5

G5 gives the current path and says Automatically fetches when charging on Wi-Fi. A2 suggests manual or longer fetch intervals.

### `5g_mode` (high, apply_safe: true)
**Sources:** A3, A4, G6

5G Auto enables Smart Data mode and saves battery; 5G On might reduce battery life (A4). Apple gives no hours figure.

### `location_services` (high, apply_safe: false)
**Sources:** A2, A7, G7

A2 suggests turning off Location Services for apps to improve battery life.

### `system_services_location` (medium, apply_safe: false)
**Sources:** A7, G7

Sources confirm the path and per-service switches. The specific Off recommendations and any saving are unverified project heuristics, so changes need review. Toggle names should be confirmed on-device.

### `system_haptics` (medium, apply_safe: true)
**Sources:** G8

G8 confirms the toggle. No Apple battery claim; unverified.

### `keyboard_haptics` (medium, apply_safe: true)
**Sources:** A6, G8

A6: "Turning on keyboard haptics might affect the battery life of your iPhone."

### `notification_app_count` (medium, apply_safe: false)
**Sources:** A2, A3, G9

A2 and A3 say notifications that wake the display or device can be adjusted. The limit of 15 apps is an unsourced heuristic.

### `power_mode` (high, apply_safe: true)
**Sources:** A3, G2

Adaptive Power needs iOS 26 or later and a supported iPhone (G2: iPhone 15 Pro or later). Low Power Mode Off is the audit baseline, a project choice.

---

## Coverage Summary

| Category | Items | High-impact | Medium-impact |
|----------|-------|-------------|---------------|
| Battery Health & Drainers | 2 | 2 | 0 |
| Display | 4 | 3 | 1 |
| Background Activity | 2 | 2 | 0 |
| Connectivity & Location | 3 | 2 | 1 |
| Notifications/Haptics/Widgets | 3 | 0 | 3 |
| Power Mode | 1 | 1 | 0 |
| **Total** | **15** | **10** | **5** |

apply_safe breakdown: 9 true (Apply Run may propose automatically), 6 false (require human approval).

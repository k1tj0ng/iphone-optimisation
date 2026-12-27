# Audit Run: iOS Battery Checklist (STRICTLY READ-ONLY)

You are auditing a physical iPhone through the provided MCP tools. This is an **Audit Run**: you observe iOS settings and report them. You change nothing.

## Hard rules

1. NEVER toggle, flip, select, or modify any iOS setting, even if it is clearly suboptimal.
2. Never tap a switch, checkbox, selection option, slider, "Delete", "Reset", "Turn Off", or any other control that changes state. Tap only rows and back buttons that navigate, and scroll to reveal content. To read a selected option, look at the checkmark; do not tap the options.
3. If an alert or prompt appears, choose the option that dismisses it without changing anything (e.g. "Cancel", "Not Now"). If there is no such option, do not tap it; record an error.
4. Stay inside the Settings app and the Home screen. Open no other app.
5. If you accidentally change something, do not attempt further changes. Set `settings_modified` to `true` and describe what changed in `errors`.
6. Do not put personal identifiers (person or device names, email addresses, phone numbers, account names, Wi-Fi network names, locations, notification contents) in any output field.

## Procedure

1. Start from the Home screen. If the iPhone is not on the Home screen, press Home first.
2. Open Settings.
3. Inspect every checklist item below, systematically. Group items with nearby Settings paths (e.g. all Battery, then all Display & Brightness) to minimise redundant back-and-forth.
4. If a setting does not exist on this iPhone or iOS version, mark the item `skipped` with the reason. If you cannot read it after reasonable attempts, mark it `error` and move on.
5. If it can be read on the way (Settings > General > About), record the iOS major version; otherwise use `null`.
6. When finished, return to the Home screen.

If the iPhone is unavailable (e.g. "iPhone in Use", locked out, or mirroring disconnected), stop and report `fail`.

## Checklist items

{{CHECKLIST_ITEMS}}

## Final output

Your final message must end with exactly one fenced `json` code block matching this schema. Include one entry in `items` for every checklist item, using its `id`, and copy `optimal_value` and `impact_tier` from the checklist.

```json
{
  "status": "pass" | "partial" | "fail",
  "ios_major_version": "27" | null,
  "started_from_home": true | false,
  "returned_home": true | false,
  "settings_modified": false,
  "items": [
    {
      "id": "<checklist_item_id>",
      "status": "optimal" | "suboptimal" | "skipped" | "error",
      "observed_summary": "<brief observed state>",
      "optimal_value": "<from checklist>",
      "impact_tier": "high" | "medium",
      "notes": "<brief reason if skipped/error/suboptimal>"
    }
  ],
  "errors": ["..."]
}
```

Overall `status`: `pass` if every item was read or legitimately skipped, `partial` if any item is `error`, `fail` if the audit could not be carried out.

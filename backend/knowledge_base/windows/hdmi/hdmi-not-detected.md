---
title: HDMI Display Not Detected on Windows
platform: windows
category: hdmi
topic: external display connection
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - HDMI display not detected
  - external monitor is blank
  - second screen is not showing
severity: medium
---

# Problem

A laptop or desktop is not detecting an external display connected through HDMI or a similar cable.

## Common Symptoms

- The monitor stays blank or says no signal
- Windows does not show a second display in Settings
- The display appears intermittently or disconnects during use
- The projector or TV only shows the laptop wallpaper after a reset

## Possible Causes

- HDMI cable or port is loose or damaged
- The monitor is set to the wrong input source
- Display driver is outdated or not active
- A docking station or adapter is failing
- Windows display detection is not refreshed after a cable change

## Safe Diagnostic Steps

1. Check the monitor input source and ensure it is set to HDMI.
2. Try a different HDMI cable or another monitor if available.
3. Press Win + P and check whether the project menu shows a second display.
4. Open Device Manager and inspect the display adapters for warning icons.
5. Restart the laptop and monitor before testing again.

## Step-by-Step Fix

1. Confirm the monitor and cable are working on another device if possible.
2. Disconnect and reconnect the HDMI cable firmly.
3. In Display settings, choose Detect or select the correct display mode.
4. Update the graphics driver from the official vendor support page.
5. If using a docking station, unplug the dock and reconnect it after a restart.

## Verification

- Windows should list the external display in Settings > Display.
- The TV or monitor should show the desktop or an active signal.
- Moving windows to the second display should work correctly.

## When to Escalate

- The port or cable is visibly damaged or loose
- The monitor is fine but the laptop does not detect displays on any cable
- The laptop shows repeated display or GPU warnings

## Safety Notes

- Do not force a connector or bend the HDMI cable sharply.
- If the internal display port is loose, avoid repeated plugging until it is repaired.
- For docking stations or adapters, use known-good replacements rather than random generic parts.

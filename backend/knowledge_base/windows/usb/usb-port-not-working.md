---
title: USB Port Not Working on Windows
platform: windows
category: usb
topic: port and device connection failure
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - USB port is not working
  - external device is not detected
  - USB flash drive does not appear
severity: medium
---

# Problem

A USB port does not detect a device, charges it inconsistently, or disconnects frequently.

## Common Symptoms

- A USB drive, mouse, or printer is not recognized
- The device appears and then disappears repeatedly
- The port charges a phone slowly or not at all
- The system shows a device not recognized warning

## Possible Causes

- Dust or debris blocking the port
- Loose or damaged cable or adapter
- Driver issue with the USB controller
- Power management disabled the port
- A failing internal USB port or damaged hub

## Safe Diagnostic Steps

1. Try the same device in a different USB port.
2. Test a different USB device in the same port.
3. Open Device Manager and expand Universal Serial Bus controllers.
4. Check for yellow warning icons or repeated disconnects.
5. Restart the laptop and re-test after the power cycle.

## Step-by-Step Fix

1. Clean the port gently with a dry soft brush or compressed air.
2. Disconnect all USB devices and restart the laptop.
3. Update or reinstall the USB controller driver in Device Manager.
4. If the port is on a docking station, unplug and reconnect it.
5. Replace the cable or adapter if the device works in other ports but not this one.

## Verification

- The device should show up in File Explorer or the taskbar notification area.
- The USB device should stay connected without repeated disconnects.
- The port should recognize both storage and input devices.

## When to Escalate

- Multiple USB ports fail at the same time
- Power or data is inconsistent even with a known-good cable
- The port is physically loose or damaged

## Safety Notes

- Do not force a connector into a USB port that feels misaligned.
- If internal USB hardware is failing, do not keep unplugging cables repeatedly.
- Water, dust, or repeated physical stress can damage the port and require repair.

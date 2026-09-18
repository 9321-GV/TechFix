---
title: Bluetooth Not Connecting on Windows
platform: windows
category: networking
subcategory: bluetooth
topic: pairing and connection failure
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - Bluetooth is not connecting
  - Bluetooth device pair fails
  - device keeps disconnecting
severity: medium
---

# Problem

A Bluetooth mouse, headset, speaker, or other device fails to pair or stay connected to the laptop.

## Common Symptoms

- The device shows as available but will not pair
- The headphone or mouse disconnects repeatedly
- Bluetooth settings show a failed connection or no audio device found

## Possible Causes

- Device is out of range or has low battery
- Bluetooth is disabled or the adapter driver is outdated
- Other devices are interfering with pairing
- The device was paired but the connection is stale or corrupted

## Safe Diagnostic Steps

1. Open Settings > Bluetooth & devices.
2. Remove the device from the paired list and try pairing again.
3. Confirm the device has power and is in range.
4. Open Device Manager and check for Bluetooth adapter warnings.
5. Disable and re-enable Bluetooth to refresh the connection.

## Step-by-Step Fix

1. Turn the device off and back on before pairing again.
2. Remove the current pairing and add it again from the connection list.
3. Update the Bluetooth adapter driver in Device Manager.
4. Reboot the laptop if the adapter still fails to list devices.
5. Try the device on another computer if it continues to fail.

## Verification

- The device should appear as connected in Bluetooth settings.
- Audio or mouse input should work normally.
- The laptop should keep the connection without frequent disconnects.

## When to Escalate

- The Bluetooth adapter is missing from Device Manager
- The laptop fails to pair with multiple devices
- The issue started after a hardware or drop-related problem

## Safety Notes

- Avoid pairing unknown devices when you do not intend to connect them.
- If Bluetooth hardware is physically damaged, repair or replacement is safer than repeated resets.
- Keep the driver updated from the manufacturer support page for best reliability.

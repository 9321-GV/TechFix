---
title: Device Manager Problems on Windows
platform: windows
category: device_manager
topic: hardware status and driver checks
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - device manager shows warning icons
  - device is missing
  - hardware not detected
severity: medium
---

# Problem

Windows shows a device as missing, disabled, or broken in Device Manager, which usually means a driver or hardware connection issue needs investigation.

## Common Symptoms

- A device appears with a yellow warning icon
- A USB port, network adapter, or display device is missing
- An external device is recognized only intermittently
- The laptop shows errors after updates or changes to hardware

## Possible Causes

- Driver was not installed correctly
- Device is disabled or hidden
- Hardware connector or port is physically faulty
- Windows has a generic driver instead of the right manufacturer one
- There is a hardware conflict or a failing device

## Safe Diagnostic Steps

1. Press Win + X and open Device Manager.
2. Expand the relevant category such as Display adapters, Network adapters, or Universal Serial Bus controllers.
3. Look for yellow exclamation marks or entries labeled Unknown device.
4. Right-click the device and select Properties to inspect the error code.
5. Check whether the device appears under Hidden devices or is missing altogether.

## Step-by-Step Fix

1. Update the driver for the affected device.
2. If the device is disabled, right-click it and choose Enable device.
3. If Windows cannot find the correct driver, use the laptop or device maker support page.
4. Uninstall the device and scan for hardware changes to force a re-detection.
5. Restart the laptop after the driver fix.

## Verification

- The device should appear under the correct section with no warning icon.
- The hardware should function normally after the fix.
- Device Manager should stop showing repeated errors for the same component.

## When to Escalate

- The device is missing even after reinstalling drivers
- The laptop has a hardware error code that points to faulty internal hardware
- The part failed after a drop, liquid spill, or impact

## Safety Notes

- Avoid uninstalling multiple driver categories at once without a reason.
- Do not force hardware changes in a damaged laptop without professional guidance.
- If the issue affects an internal component such as the GPU or motherboard, service may be required.

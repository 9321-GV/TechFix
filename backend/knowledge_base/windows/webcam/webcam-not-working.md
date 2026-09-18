---
title: Webcam Not Working on Windows
platform: windows
category: webcam
topic: camera failure
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - webcam is not working
  - camera shows black screen
  - app cannot access the camera
severity: medium
---

# Problem

A built-in or external webcam is not showing a live image or is blocked from apps that need it.

## Common Symptoms

- The camera preview stays black
- Apps say the camera is not available or in use
- The webcam is missing in Device Manager or privacy settings
- Video calls show a broken image or an error message

## Possible Causes

- App permission is denied
- Webcam driver has a problem or is disabled
- Another app is using the camera
- Privacy settings block the camera
- Hardware failure or damaged lens connection

## Safe Diagnostic Steps

1. Open Windows Settings > Privacy & security > Camera.
2. Make sure camera access is enabled for the app.
3. Open Device Manager and look for the camera under Imaging devices.
4. Check whether another app is already using it.
5. Test the camera in the built-in Camera app.

## Step-by-Step Fix

1. Close all apps using the camera, then try again.
2. Re-enable the camera in Privacy settings if it was blocked.
3. Update or reinstall the camera driver in Device Manager.
4. Restart the laptop after the driver update.
5. If the hardware still fails, test the external camera on another port or laptop.

## Verification

- The Camera app should show a live image.
- Video apps should allow the camera without errors.
- The camera should stop showing a black screen or blocked access message.

## When to Escalate

- The webcam is still missing from Device Manager
- The image is black even after permissions and drivers are corrected
- The camera was damaged by impact or liquid exposure

## Safety Notes

- Do not open the laptop bezel to inspect the webcam unless the device is designed for it.
- If the camera is damaged, keep using a USB webcam or seek service.
- Do not share or record private content without checking app permissions.

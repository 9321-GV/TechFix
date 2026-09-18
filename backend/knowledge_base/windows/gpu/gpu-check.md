---
title: How to Check if a GPU Is Working on Windows
platform: windows
category: gpu
subcategory: diagnostics
topic: gpu health
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
  - desktop
symptoms:
  - GPU not detected
  - graphics not working
  - game uses wrong graphics adapter
severity: high
---

# Problem

A laptop or desktop may not be using its dedicated GPU correctly, or the GPU may appear missing or unstable.

## Common Symptoms

- Games or creative apps use the wrong graphics card
- Device Manager shows a generic display adapter
- Graphics look blurry, stutter, or flicker
- Apps crash when they try to use 3D acceleration

## Possible Causes

- GPU driver is missing, outdated, or incompatible
- Integrated graphics is being used instead of the dedicated GPU
- Windows disables the device or the driver did not install correctly
- Software or power settings are limiting graphics performance

## Safe Diagnostic Steps

1. Press Win + X and open Device Manager.
2. Expand Display adapters and check whether the dedicated GPU is listed.
3. If you see "Microsoft Basic Display Adapter" or a generic adapter, the dedicated GPU is likely not installed correctly.
4. Press Win + R, type `dxdiag`, and select the Display tab.
5. Confirm the GPU name, driver version, and memory information appear correctly.
6. Open Task Manager > Performance > GPU to check whether the dedicated GPU is active.

## Step-by-Step Fix

1. Download the latest official driver from the laptop maker or from NVIDIA/AMD/Intel.
2. In Device Manager, right-click the display adapter and select Update driver.
3. If a generic adapter appears, uninstall and reinstall the correct driver.
4. In Windows Settings > System > Display > Graphics, set the app to use the high-performance GPU when relevant.
5. Restart the laptop after the driver is installed.

## Verification

- Device Manager should show the correct GPU name instead of a generic adapter.
- Task Manager should show GPU usage during a graphics-heavy task.
- Games and rendering apps should use the dedicated GPU as expected.

## When to Escalate

- The GPU still does not appear after installing the official driver
- The laptop has overheating, artifacting, or black screens during use
- Device Manager shows a hardware error or no device found

## Safety Notes

- Do not download drivers from random third-party websites.
- If the GPU is integrated into the motherboard on a laptop, do not open the chassis unless you are trained and the warranty allows it.
- Constant crashes, artifacts, or no display can indicate failing hardware and should be inspected by a technician.

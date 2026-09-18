---
title: GPU Graphics Artifacts on Windows
platform: windows
category: gpu
subcategory: artifacts
topic: visual artifacts
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - strange lines or blocks on screen
  - incorrect colors
  - screen flickering
severity: high
---
# Problem

The GPU produces visual artifacts such as lines, blocks, incorrect colors, or flickering on the screen.

# Common Symptoms

- Lines, dots, or blocks appear on the screen during use
- Colors look wrong or washed out
- The screen flickers or flashes
- Artifacts appear only during graphics-heavy tasks or across the whole display
- The artifacts disappear when the GPU load is reduced

# Possible Causes

- The GPU driver is outdated or corrupted
- The GPU is overheating
- The GPU is not receiving sufficient power
- The display cable or port is loose or damaged
- The GPU hardware is failing
- A Windows Update installed an incompatible driver

# Safe Diagnostic Steps

1. Open Task Manager (Ctrl + Shift + Esc) and check the "Performance" tab for GPU temperature
2. Open `dxdiag` (Win + R, then type `dxdiag`) and check the "Display" tab for the GPU name and driver
3. Check whether the artifacts appear on the login screen or only during use
4. Connect an external monitor to the laptop and check whether the artifacts appear there too
5. Check whether the artifacts appear only on battery or only when plugged in

# Step-by-Step Fix

1. Download and install the latest GPU driver from the manufacturer's website
2. If the driver update does not help, roll back to the previous driver version in Device Manager
3. Restart the laptop after driver changes
4. Check whether the artifacts appear on an external monitor. If they do, the issue is likely with the GPU hardware. If they do not, the issue may be with the laptop display or cable.
5. If the GPU is overheating, ensure vents are not blocked and the fan is working

# Verification

- The screen no longer shows lines, blocks, or incorrect colors
- The GPU temperature stays within normal limits during use
- An external monitor shows a clean image

# When to Escalate

- Artifacts appear on an external monitor, indicating a GPU hardware issue
- The GPU shows visible physical damage or has been exposed to liquid
- Device Manager shows a Code 43 error for the GPU
- The GPU is overheating and the fan is not working

# Important Safety Notes

- Do not open the laptop chassis to inspect the GPU unless you are trained and the warranty allows it
- Laptops typically solder GPUs to the motherboard; GPU replacement requires professional service
- If the laptop has been exposed to liquid, turn it off immediately and seek professional repair
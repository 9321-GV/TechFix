---
title: GPU Crashes on Windows
platform: windows
category: gpu
subcategory: crashes
topic: GPU crash
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - GPU crashes during games or apps
  - display driver crash
  - screen goes black or shows artifacts
severity: high
---
# Problem

The dedicated GPU crashes or hangs during use, causing the screen to freeze, go black, or show visual artifacts.

# Common Symptoms

- Screen freezes or shows strange patterns during graphics-heavy tasks
- The display driver stops responding and recovers
- Games or graphics apps crash to desktop
- The laptop restarts unexpectedly during GPU-intensive tasks
- Visual artifacts (lines, blocks, or incorrect colors) appear on screen

# Possible Causes

- The GPU driver is outdated or incompatible
- The GPU is overheating and throttling or crashing
- The GPU is not receiving enough power (common on laptops using battery)
- A game or application is using GPU features the hardware does not support
- A Windows Update installed a problematic driver version
- The GPU is physically damaged or failing

# Safe Diagnostic Steps

1. Open Task Manager (Ctrl + Shift + Esc) and check the "Performance" tab for GPU temperature and usage
2. Open `dxdiag` (Win + R, then type `dxdiag`) and check the "Display" tab for the GPU name and driver
3. Check whether the crash happens on battery power or only when plugged in
4. Note whether the crash happens with a specific application or across all graphics-heavy tasks
5. Check the Windows Event Viewer for GPU or driver-related error messages

# Step-by-Step Fix

1. Download and install the latest GPU driver from the laptop manufacturer's website or from NVIDIA, AMD, or Intel
2. If the crash happens on battery power, connect the laptop to a power outlet and test again
3. Close all unnecessary applications and restart the laptop
4. If the crash happens with a specific game or app, update that application to the latest version
5. Lower graphics settings in the crashing application to see if the GPU can handle reduced load
6. If the driver update does not help, use Device Manager to roll back to the previous driver version

# Verification

- Graphics-heavy applications run without crashing
- The GPU temperature stays within normal limits during use
- The screen does not show artifacts or freeze

# When to Escalate

- The GPU crashes even with the latest driver and at reduced graphics settings
- The laptop overheats and shuts down unexpectedly
- The GPU shows visible physical damage or has been exposed to liquid
- Device Manager shows a Code 43 error for the GPU

# Important Safety Notes

- Do not open the laptop chassis to inspect the GPU unless you are trained and the warranty allows it
- Laptops typically solder GPUs to the motherboard; GPU replacement requires professional service
- If the laptop has been exposed to liquid, turn it off immediately and seek professional repair
---
title: GPU Driver Problem on Windows
platform: windows
category: gpu
subcategory: drivers
topic: driver failure
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - GPU driver stopped responding
  - display driver crash
  - graphics artifacts after driver update
severity: medium
---
# Problem

The dedicated GPU driver is missing, outdated, corrupted, or incompatible with Windows.

# Common Symptoms

- Screen freezes or flickers, especially during graphics-heavy tasks
- Error messages about the display driver stopping responding and recovering
- Applications that rely on GPU acceleration crash or refuse to start
- The display adapter shows a generic name in Device Manager

# Possible Causes

- A Windows Update installed an incompatible or generic graphics driver
- The GPU driver was manually uninstalled and not reinstalled
- The installed driver version is too old for the current Windows build
- A driver conflict occurs between integrated and dedicated GPUs
- The driver installer was corrupted during download

# Safe Diagnostic Steps

1. Press Win + X and select Device Manager
2. Expand "Display adapters" and note the GPU name and driver version
3. Right-click the GPU and select "Properties" → "Driver" tab to check the driver date and version
4. Visit the laptop manufacturer's support page or the GPU manufacturer (NVIDIA/AMD/Intel) website to compare the installed version
5. Open `dxdiag` from the Run dialog (Win + R) to confirm the driver details under the Display tab

# Step-by-Step Fix

1. Download the latest GPU driver from the laptop manufacturer's website or from NVIDIA, AMD, or Intel
2. In Device Manager, right-click the GPU and select "Uninstall device" → check "Attempt to remove the driver for this device"
3. Restart the laptop so Windows reinstalls a basic driver or leaves the slot empty
4. Run the downloaded driver installer and follow the prompts
5. Restart the laptop after installation completes
6. Verify the driver version matches the latest release

# Verification

- Device Manager shows the correct GPU name with a current driver date under "Display adapters"
- `dxdiag` shows the correct GPU name, driver version, and driver date on the Display tab
- Graphics-heavy applications run without driver-crash messages

# When to Escalate

- The driver repeatedly crashes or rolls back to a previous version after updating
- Windows shows a Code 43 error for the GPU in Device Manager (indicating a hardware communication failure)
- The laptop has visible physical damage near the GPU area

# Important Safety Notes

- Always download GPU drivers from the manufacturer's official website
- Do not use third-party driver updater tools; they may install incompatible drivers
- If the laptop is under warranty, contact the manufacturer before attempting a driver-related hardware fix

---
title: GPU Not Detected on Windows
platform: windows
category: gpu
subcategory: detection
topic: gpu not showing
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - GPU not showing in Device Manager
  - no graphics acceleration
  - games or apps use integrated graphics only
severity: high
---
# Problem

Windows does not detect or list the dedicated graphics card (GPU) in Device Manager or in apps that should use it.

# Problem

The dedicated GPU is present in the laptop but Windows treats it as unavailable, uses integrated graphics only, or shows a generic or unknown graphics adapter.

# Common Symptoms

- Device Manager shows "Unknown device" or "Basic display adapter" instead of the GPU name
- Apps that need a dedicated GPU fall back to integrated graphics
- Games or graphics software refuse to start or run poorly
- No GPU acceleration available in settings or developer tools

# Possible Causes

- The GPU driver is missing, outdated, or incompatible
- The GPU is disabled in Device Manager or in BIOS/UEFI
- The laptop is running on battery and a power plan limits the GPU
- The GPU hardware is not seated properly (rare on laptops)
- Windows Update installed an incompatible driver

# Safe Diagnostic Steps

1. Open Device Manager by pressing Win + X and selecting Device Manager
2. Expand "Display adapters" and note what is listed
3. If the GPU name is missing, expand "Other devices" for an unknown device
4. Open the Run dialog (Win + R), type `dxdiag`, and press Enter to launch DirectX Diagnostic Tool
5. On the "Display" tab, check whether the dedicated GPU is listed and its manufacturer

# Step-by-Step Fix

1. Download the latest GPU driver from the laptop manufacturer's support website or from NVIDIA, AMD, or Intel depending on the GPU
2. In Device Manager, right-click the unknown or generic display adapter and select "Update driver" → "Search automatically for drivers"
3. If automatic update fails, use the downloaded driver installer and follow its instructions
4. Restart the laptop after installing the driver
5. If the GPU still does not appear, open Device Manager, click "Action" → "Scan for hardware changes"

# Verification

- Open Device Manager and confirm the GPU name appears under "Display adapters"
- Launch `dxdiag` and check the "Display" tab shows the correct GPU name and manufacturer
- Run a graphics-heavy application and confirm it uses the dedicated GPU

# When to Escalate

- The GPU is still not detected after installing the latest manufacturer driver
- Device Manager shows a hardware error code related to the GPU slot
- The laptop physically shows no display output on an external monitor through the GPU
- You suspect the GPU is not seated correctly or has visible damage

# Important Safety Notes

- Do not open the laptop chassis to inspect or reseat the GPU unless you are trained and the warranty allows it
- Laptops solder GPUs to the motherboard in most models; physical reseating requires professional service
- Always download drivers from the manufacturer's official website, not from third-party download sites

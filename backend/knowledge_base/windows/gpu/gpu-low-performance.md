---
title: GPU Low Performance on Windows
platform: windows
category: gpu
subcategory: performance
topic: low GPU performance
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - games run slowly
  - GPU not using full capability
  - frame rate drops
severity: medium
---
# Problem

The dedicated GPU is present and detected but does not perform as expected in games or graphics applications.

# Common Symptoms

- Games run at low frame rates despite adequate hardware
- Graphics settings are set to high but the game still looks poor
- The GPU is not being used even though it is available
- The laptop is using integrated graphics instead of the dedicated GPU
- Applications that should use the GPU run slowly

# Possible Causes

- Windows is using the integrated GPU instead of the dedicated GPU
- The power plan limits GPU performance on battery
- The GPU driver is outdated or misconfigured
- The application is configured to use integrated graphics
- The laptop is running on battery and power-saving settings limit the GPU

# Safe Diagnostic Steps

1. Open Task Manager (Ctrl + Shift + Esc) and check the "Performance" tab for GPU usage
2. Open `dxdiag` (Win + R, then type `dxdiag`) and check the "Display" tab for the active GPU
3. Check the power plan in the Control Panel or Settings app
4. Check whether the application has a setting to select which GPU to use
5. Check whether the laptop is running on battery or AC power

# Step-by-Step Fix

1. Connect the laptop to a power outlet if it is running on battery
2. Change the power plan to "Best performance" in the Control Panel or Settings app
3. In the GPU manufacturer's control panel (NVIDIA Control Panel or AMD Software), set the preferred graphics processor to the dedicated GPU
4. In the application's settings, ensure the dedicated GPU is selected for rendering
5. Update the GPU driver to the latest version from the manufacturer's website
6. Restart the laptop after making these changes

# Verification

- Games or graphics applications run at higher frame rates
- Task Manager shows the dedicated GPU being used during graphics-heavy tasks
- The laptop performs better when connected to AC power

# When to Escalate

- Performance does not improve after all software settings are checked
- The GPU is detected but shows abnormally low clock speeds in monitoring tools
- The laptop has been exposed to liquid or has visible physical damage

# Important Safety Notes

- Do not attempt to modify GPU hardware or cooling systems
- Laptops with soldered GPUs cannot have the GPU replaced separately
- Always download drivers from the manufacturer's official website
---
title: GPU High Usage on Windows
platform: windows
category: gpu
subcategory: performance
topic: high GPU utilization
os_versions:
  - Windows 10
  - Windows 11
device_types:
  - laptop
symptoms:
  - GPU usage stays near 100%
  - laptop gets hot during normal tasks
  - graphics performance drops
severity: medium
---
# Problem

The dedicated GPU is running at very high usage even when the laptop is not running graphics-intensive applications.

# Common Symptoms

- GPU usage in Task Manager or GPU monitoring tools stays near 100% during idle or light tasks
- The laptop fan runs loudly even when the workload is light
- Apps that should use the GPU run slowly or stutter
- The laptop feels warm or hot during normal use

# Possible Causes

- A background application is using GPU acceleration continuously
- The GPU driver is misconfigured or running an outdated version
- Windows is using the dedicated GPU for desktop composition when integrated graphics would suffice
- Malware or an unknown process is consuming GPU resources
- A stuck or hanging application is still holding the GPU

# Safe Diagnostic Steps

1. Open Task Manager with Ctrl + Shift + Esc and click the "Performance" tab
2. Select "GPU" and note which process is using the most GPU resources
3. In Task Manager's "Processes" tab, sort by GPU usage to identify the offending process
4. Close any unnecessary applications that show high GPU usage
5. Open `dxdiag` (Win + R, then type `dxdiag`) to confirm which GPU is active

# Step-by-Step Fix

1. In Task Manager, identify the process using the most GPU and close it if it is not needed
2. Restart the laptop to clear any stuck processes
3. Check whether the GPU driver needs an update by comparing the installed version with the manufacturer's website
4. Disable GPU acceleration for specific applications that do not need it: open the app's settings and look for "Hardware acceleration" or "GPU acceleration" and turn it off
5. Change the power plan to "Best power efficiency" or "Power saver" to reduce GPU load during light tasks
6. If a specific app is causing high GPU usage, try updating or reinstalling that application

# Verification

- GPU usage drops to below 20% during light tasks (browsing, documents)
- Laptop temperature and fan noise decrease during normal use
- Task Manager Performance tab shows GPU usage proportional to actual workload

# When to Escalate

- GPU usage remains near 100% after closing all applications and restarting
- The laptop overheats and shuts down unexpectedly
- The GPU usage pattern is abnormal (e.g., high usage when the laptop is off or in sleep)

# Important Safety Notes

- Do not attempt to modify GPU hardware or cooling systems on a laptop unless you are a trained technician
- If the laptop overheats and shuts down, let it cool completely before use and check vents for blockage
- Laptops with soldered GPUs cannot have the GPU replaced separately; motherboard repair requires professional service
